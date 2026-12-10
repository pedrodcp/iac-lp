# iac-lp

AWS infrastructure in Terraform, delivered by GitHub Actions the way I'd want it at work: every change goes through a pull request, CI posts the plan, and nothing touches AWS without a short-lived OIDC role.

It's a test/learning project to refresh terraform and cloud concepts, so it runs on a personal account (free tier with some credits). But the pipeline is the real thing.

## What's in it

- **3 environments:** `dev` and `staging` (VPC + EC2) and `k8s` (VPC + EKS cluster with an app deployed through Helm, plus a GPU inference demo).
- **A GPU inference demo** on the `k8s` cluster: a T4 node, the NVIDIA GPU Operator, vLLM serving a small open model, and GPU monitoring with Prometheus and Grafana.
- **2 reusable modules:** `network` and `compute`.
- **A PR pipeline** that runs `fmt`, `validate`, tflint and Checkov, then posts a plan for every environment as a PR comment.
- **Apply on merge**, promoting `dev` to `staging` in order.
- **A guarded destroy workflow** I trigger it by hand.
- **No AWS keys in GitHub** CI assumes IAM roles through GitHub's OIDC provider, with a read-only role for plans and a separate role for applies.

## How a change flows

```mermaid
flowchart LR
    PR[Pull request] --> C[fmt / validate / tflint / Checkov]
    C --> P["Plan: dev, staging, k8s<br/>(read-only role)"]
    P --> CM[Plan posted as PR comment]
    CM --> M[Merge to main]
    M --> D[Apply dev] --> S[Apply staging]
    M --> K["Apply k8s<br/>(on envs/k8s changes)"]
    X[Manual dispatch] --> G[Guard checks] --> DS[Destroy one env]
```

**On a pull request** (`terraform-pr.yml`):

1. `terraform fmt -check`, then `terraform validate` in every `envs/*` folder.
2. tflint with the recommended Terraform preset and the AWS ruleset.
3. Checkov as a hard gate. Every skipped check is listed with a reason in `.checkov.yaml` or inline.
4. A plan for `dev`, `staging` and `k8s` in parallel, using the **plan role**. Each environment gets one PR comment with the summary line and the full plan folded inside. The comment is updated on each push, so the PR doesn't fill up with old plans.

**On merge to `main`:**

- `terraform_apply.yml` applies `dev`, and `staging` only after `dev` succeeds. It runs when `envs/dev`, `envs/staging` or `modules/` change.
- `terraform_k8s.yml` applies `k8s` when `envs/k8s` changes, or on manual dispatch.
- Both use the reusable `_apply.yml`: it plans to a file and applies that exact file, runs in a GitHub environment (so I can add required reviewers), and has a per-environment concurrency group so 2 applies never fight over the same state.

**Destroy** (`terraform_destroy.yml`) is manual only. I pick the environment and type its name again. It refuses anything called `prod`, `production` or `prd`, runs only from `main`, and checks that the environment folder exists.

## Access and state

`bootstrap/` creates the GitHub OIDC provider and 2 IAM roles:

| Role | Who can assume it | What it can do |
|------|-------------------|----------------|
| `iac-lp-gha-plan` | Pull request jobs from this repo only | Describe, List and Get on EC2, EKS and IAM, read on the state files, and write and delete on the state lock files |
| `iac-lp-gha-apply` | Jobs running in the `dev`, `staging` or `k8s` GitHub environments | EC2, state read and write, EKS, and IAM writes limited to roles named `iac-lp-k8s-*`, which can only get `AmazonEKS*` and `AmazonEC2ContainerRegistry*` policies attached |

The trust policies match the OIDC `sub` claim on the repo's immutable owner and repo IDs, so a renamed or recreated repo with the same name can't assume them.

On the EKS side, access entries give the apply role cluster admin and the plan role read-only. So a PR plan can read the cluster, Helm release included, without being able to change anything.

State lives in an encrypted S3 bucket with S3-native locking (`use_lockfile`, no DynamoDB table), one key per environment under `iac-lp/<env>/`.

## GPU inference demo

The `k8s` environment also runs a small GPU inference demo. It all lives in `envs/k8s`, so it shares the cluster's state, pipeline and destroy.

![Grafana DCGM dashboard: GPU temperature and power under load](docs/img/07a-grafana-dcgm-temp-power.png)

### What runs

- **GPU node group:** 1 on-demand `g4dn.xlarge` (NVIDIA T4, 16 GB) on the EKS AL2023 NVIDIA AMI, with a 100 GiB gp3 root disk. It's tainted `nvidia.com/gpu`, so only pods that ask for the GPU land on it.
- **NVIDIA GPU Operator** (v26.7.3) through `helm_release`. The AMI already ships the driver and container toolkit, so those are off in the operator. It runs the device plugin, GPU feature discovery, DCGM exporter and the validator.
- **vLLM** (v0.34.0) serving `Qwen/Qwen2.5-1.5B-Instruct` from a small local chart in `envs/k8s/charts/vllm`. It runs in fp16 (`--dtype=half`), because the T4 has no bfloat16.
- **Monitoring:** kube-prometheus-stack (94.5.0) scrapes DCGM exporter and vLLM's `/metrics` through ServiceMonitors. Grafana loads the DCGM dashboard from the same dcgm-exporter version the operator ships.

Terraform installs them in order with `depends_on`: monitoring first (it brings the ServiceMonitor CRD), then the operator, then vLLM. Destroy runs in reverse.

Nothing is exposed outside the cluster. I reach everything with `kubectl port-forward`. The `demo_port_forwards` output has the commands:

```bash
kubectl -n inference port-forward svc/vllm 8000:8000
kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80
kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090:9090
```

```bash
curl -s localhost:8000/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model": "qwen2.5-1.5b", "messages": [{"role": "user", "content": "Hello"}], "max_tokens": 80}'
```

### What it did under load

With 40 requests at a time against the 1.5B model, vLLM generated about 1,350 tokens per second, and GPU utilisation stayed at 100% for most of the run. Power went up to about 71 W (the T4's limit is 70 W) and the temperature to 42 °C. The p95 time to first token stayed around 0.1 s at 40 requests at a time, and went up to about 9 s when I pushed it to 200.

| | |
|---|---|
| ![GPU and Tensor Core utilisation in Grafana](docs/img/07b-grafana-dcgm-gpu-util.png) | ![vLLM tokens per second in Prometheus](docs/img/09-prom-tokens-per-second.png) |
| ![nvidia-smi from the vLLM pod](docs/img/05-nvidia-smi.png) | ![Prometheus targets for DCGM, the GPU Operator and vLLM](docs/img/08-prometheus-targets.png) |

The rest of the screenshots are in [`docs/img`](docs/img): the PR plan, the apply run, the nodes, the operator pods, a chat answer, p95 time to first token and requests running.

### What issues I ran into

- **Spot didn't work in eu-north-1.** I started with spot. The quota was there, but launches failed with `UnfulfillableCapacity` for over 15 minutes, and the spot placement score for `g4dn.xlarge` was 1 out of 10 in every AZ. I switched to on-demand with `gpu_capacity_type`. Changing it replaces the node group.
- **On-demand capacity can run out too.** When I scaled the group back up after a break, launches failed with `InsufficientInstanceCapacity` in both 1a and 1b for several minutes, retrying about once a minute, until one went through. EKS showed the node group as `DEGRADED`, and the real errors were in the Auto Scaling group's activity.
- **The local chart needs a version bump.** Terraform doesn't notice a template change in `charts/vllm` unless `version` in `Chart.yaml` changes.

### Trade-offs

- **On-demand, not spot** Spot would be about a third of the price, but there was no spot T4 capacity in my AZs. `gpu_capacity_type` switches back when there is.
- **Port-forward only** No load balancer and no public endpoint.
- **No persistent storage** Prometheus and Grafana keep their data in an `emptyDir` and the model weights are downloaded on each start. Nothing outlives `terraform destroy`.
- **No secrets in Terraform** No Hugging Face token, and Grafana generates its admin password into a Secret.
- **Checkov doesn't scan the chart** The PR job runs Checkov with `framework: terraform`, so the Kubernetes manifests in `charts/vllm` aren't checked. The vLLM image runs as root and the image tag isn't a digest.

## Layout

```
bootstrap/          OIDC provider, plan and apply roles, Spot service-linked role
modules/
  network/          VPC, internet gateway, public subnets in 2 AZs, locked-down default SG
  compute/          Amazon Linux 2023 instances: IMDSv2 required, encrypted gp3, egress-only SG
envs/
  dev/              10.0.0.0/16, 1 instance
  staging/          10.1.0.0/16, 2 instances
  k8s/              10.2.0.0/16, EKS 1.37, 1-2 c7i-flex.large nodes, podinfo via helm_release
    gpu.tf          GPU node group, GPU Operator, vLLM and monitoring releases
    charts/vllm/    small local chart for vLLM
docs/img/           screenshots of the GPU demo
.github/workflows/  PR checks and plans, apply, k8s apply, destroy
```

## Trade-offs I made on purpose

This runs on my own money (free tier credits), so some production defaults are off. Each one is a skipped Checkov check with a reason, not something I missed.

- **Public subnets, no NAT gateway** Because a NAT gateway bills by the hour even when it's not in use.
- **Public EKS endpoint** GitHub-hosted runners don't have fixed IPs. In a real setup I'd use self-hosted runners inside the VPC and a private endpoint.
- **No control-plane logs, no KMS secrets encryption, no VPC flow logs, no detailed monitoring** They all cost money and add nothing to a demo cluster that I destroy after each session.
- **`instance_count` is capped at 2** by a variable validation, so a typo can't spin up 20 instances, because...money.

## To run it

What I set up first: an AWS account, Terraform 1.10 or later (CI uses 1.17.3) and admin credentials on my machine for the first step.

1. Create an S3 bucket for state and put its name in each `terraform.tf` backend block.
2. Set `local.github_sub` in `bootstrap/main.tf` to the repo's OIDC subject prefix, then apply it locally:
   ```bash
   cd bootstrap
   terraform init
   terraform apply -var state_bucket=<your-bucket>
   ```
3. In the GitHub repo, add the role ARNs from the outputs as repository variables `AWS_PLAN_ROLE_ARN` and `AWS_APPLY_ROLE_ARN`, and create the environments `dev`, `staging` and `k8s`.
4. Open a pull request. The plans show up as comments.

For the GPU demo, the account also needs G instance quota in the region: "Running On-Demand G and VT instances" (L-DB2E81BA) of at least 4 vCPUs for one `g4dn.xlarge`. New accounts start at 0, so I requested it a few days ahead.

To use `kubectl` after `k8s` is applied, set `admin_principal_arn` in `envs/k8s/variables.tf` to the role you sign in with, then run the command from the `configure_kubectl` output. I sign in with `aws login` instead of keeping long-lived access keys on my laptop:

```bash
aws eks update-kubeconfig --name iac-lp-k8s --region eu-north-1
```
