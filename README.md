# iac-lp

AWS infrastructure in Terraform, delivered by GitHub Actions the way I'd want it at work: every change goes through a pull request, CI posts the plan, and nothing touches AWS without a short-lived OIDC role.

It's a test/learning project to refresh terraform and cloud concepts, so it runs on a personal account (free tier with some credits). But the pipeline is the real thing.

## What's in it

- **3 environments:** `dev` and `staging` (VPC + EC2) and `k8s` (VPC + EKS cluster with an app deployed through Helm, plus a GPU inference demo).
- **A GPU inference demo** on the `k8s` cluster: a T4 node, the NVIDIA GPU Operator, vLLM serving a small open model, and GPU monitoring with Prometheus and Grafana.
- **An MLOps loop** on top of it: fine-tune a LoRA adapter on the same GPU, register it in MLflow, gate it against what's in production, promote or roll back, and check for drift. vLLM picks up each new version without a restart.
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

## MLOps loop

Serving a model is half the job. The other half is changing it safely. So I gave the vLLM demo a small, real task and built the loop around it: train a new version, prove it's better, ship it, go back if it isn't, and notice when the traffic stops looking like the training data.

**The task:** route bank support messages to one of 10 intents (`card_arrival`, `pin_blocked`, `exchange_rate`...). The data is a subset of [banking77](https://huggingface.co/datasets/PolyAI/banking77): 400 messages to train on, 200 held out for the gate. The model answers with just the label.

**The model:** a LoRA adapter (rank 16, attention layers only, about 17 MB) on the same `Qwen2.5-1.5B-Instruct` that vLLM already serves. An adapter instead of a full fine-tune, because vLLM can load and swap adapters at runtime on top of the base model, so a new version never needs a new deployment.

```mermaid
flowchart LR
    T["train<br/>(K8s Job on the T4)"] -->|"new version<br/>alias: staging"| R[(MLflow registry)]
    R --> E{"evaluate<br/>staging vs production"}
    E -->|"gate=failed"| X[stays in staging]
    E -->|"gate=passed"| P["promote<br/>alias: production"]
    P --> R
    R -.->|"sidecar polls aliases<br/>every 15 s"| V["vLLM<br/>intent = production<br/>intent-staging = staging"]
    P -.-> RB[rollback] -.-> R
    V --> D["drift<br/>replay traffic, compare"]
```

### How it works

Everything is one GitHub Actions workflow (`mlops.yml`), run by hand, one action per run:

| Action | What it does |
|---|---|
| `train` | Starts a K8s Job on the GPU node that fine-tunes the adapter, logs params, loss and lineage (data hash, git SHA, base model revision) to MLflow, and registers a new version with the `staging` alias. `fault=noisy-labels` flips 50% of the labels so I can prove the gate catches a bad model. |
| `evaluate` | Sends the 200 held-out messages to `staging` and to `production` (or to the bare base model before the first promotion). Tags the version `gate=passed` or `gate=failed`. |
| `promote` | Moves the `production` alias to the staging version, but only if it has `gate=passed`. |
| `rollback` | Moves `production` back to the version it replaced, and refuses if that version never passed the gate. |
| `drift` | Replays a traffic file through production and compares it with the eval set. Goes red when traffic has drifted. |

Each action exits non-zero when it refuses or fails, so a bad model shows up as a red workflow run, and the run summary has the numbers.

**The gate.** Staging has to reach 0.80 accuracy, lose at most 0.02 against what it replaces (4 messages in 200, because temperature 0 on vLLM still isn't fully deterministic), and keep p95 latency within 1.5x of production.

**Serving with no restart.** MLflow aliases are the source of truth. A small sidecar in the vLLM pod (`adapter_sync.py`) checks every 15 seconds what `production` and `staging` point at, downloads that version, and loads it into vLLM through its runtime LoRA API. Each version goes to its own path (`/adapters/v3`), so vLLM never mixes old and new weights. Promote and rollback are just an alias move in MLflow.

**Drift.** Three checks against the eval set, none of which need labels, which is the point in production: the spread of predicted labels (PSI), the length of the messages (PSI), and the share of words never seen in training. PSI above 0.2 is the usual "something changed" rule of thumb. `traffic_normal.jsonl` is 100 more messages from the same 10 intents. `traffic_shifted.jsonl` has 70 of its 100 messages from 7 intents the model never saw, which is the case the check is there to catch (results below).

**Where it runs.** MLflow is a small Deployment in the `mlops` namespace, installed by Terraform like the rest. Training runs next to vLLM on the one T4, using GPU time-slicing in the GPU Operator (2 slots on 1 GPU). The workflow uses the same apply role and the same concurrency group as `terraform_k8s.yml`, so a training run and a Terraform apply never overlap.

### What happened when I ran it

| Version | Trained on | Compared with | Accuracy | p95 latency | Gate |
|---|---|---|---|---|---|
| base model | | | 0.850 (4.5% not a valid label) | 0.126 s | |
| v1 | clean labels | base model | **0.965** | 0.297 s | failed, then passed (see below) |
| v2 | 50% wrong labels | v1 | 0.855 | 0.293 s | **failed**: 0.11 below v1 |
| v3 | clean labels | v1 | 0.965 | 0.293 s | passed, promoted |

Each training run took about 80 seconds for 150 steps on the T4, with a peak of 5.3 GB of GPU memory.

- **The adapter is clearly better than the base model.** The base model gets the obvious ones, but mixes up `pin_blocked` and `change_pin`, and 4.5% of the time it writes a sentence or makes up a label. A few real answers from the v1 gate run, logged in MLflow as `predictions.json`:

| Message | Correct label | Base model | Adapter (v1) |
|---|---|---|---|
| Can I unblock my pin? | `pin_blocked` | `change_pin` | `pin_blocked` |
| I did not get my card yet, is it lost? | `card_arrival` | `lost_or_stolen_card` | `card_arrival` |
| Please explain why my card was declined? | `declined_card_payment` | "The decline on your card payment could be due to several reasons such as insufficient funds" | `declined_card_payment` |
| How do I cancel a previous purchase | `request_refund` | `cancel_purchase` (not a label) | `request_refund` |
| My funding to my card didn't go through. | `top_up_failed` | `transfer_not_received_by_recipient` | `transfer_not_received_by_recipient` |

The last one is one of the 7 messages in 200 the adapter still gets wrong.

- **The gate caught the bad model.** v2 was trained on 50% wrong labels. Its training loss never went near zero, it scored 0.855, and it was tagged `gate=failed`, which `promote` refuses.
- **v1 failed the gate first, for the wrong reason.** See the issues below.
- **The drift check caught the shifted traffic, and stayed quiet on normal traffic.** Both runs were against v3 in production:

| | normal traffic | shifted traffic | limit |
|---|---|---|---|
| predicted-label PSI | 0.017 | **0.768** | 0.2 |
| input-length PSI | 0.105 | 0.029 | 0.2 |
| unseen-word rate (eval set: 0.056) | 0.046 | **0.151** | 2x the eval set |
| result | no drift | **drift**, workflow red | |

With shifted traffic, 89 of the 100 answers were still valid labels (on the eval set it was 200 of 200). The model mostly forces the 7 unknown intents into the closest ones it knows: `change_pin` (16), `lost_or_stolen_card` (15) and `top_up_failed` (12) were the top 3. That's why prediction drift matters: most of the wrong answers look perfectly normal, so there's no error to alert on. Input length barely moved (PSI 0.029), so on its own that check would have missed it, which is why there are three.

![MLflow registry: v3 in production, v2 failed the gate](docs/img/13-mlflow-registry-versions.png)

| | |
|---|---|
| ![Training loss: clean labels drop to ~0, 50% noisy labels stay around 0.3-0.5](docs/img/14-mlflow-train-loss.png) | ![GPU memory: vLLM holds 6.8 GB, each training run takes the T4 to about 15 GB of 16](docs/img/16-prom-gpu-memory-training.png) |

![The adapter-sync sidecar moved through versions 1 to 3 while the vLLM pod never restarted](docs/img/15-adapter-sync-no-restart.png)

The sidecar log is the part I like most: versions 1, 2 and 3 went through staging and production while the vLLM pod stayed up with 0 restarts. In Prometheus you can see the 3 training runs as the spikes: vLLM sits at 6.8 GB and training takes the T4 to about 15 GB of its 16 GB.

### What issues I ran into

- **A latency ratio against the base model is unfair.** My first gate said staging must be within 1.5x the p95 of what it replaces. Against the bare base model, v1 failed at 2.4x (0.297 s vs 0.126 s), and any LoRA adapter would, however well it's trained, because the adapter adds work to every request. So before the first promotion the gate uses a fixed ceiling of 0.5 s instead, and the 1.5x ratio applies from then on, when it's adapter against adapter.
- **MLflow kept getting OOMKilled.** MLflow 3's server starts a job runner with about 8 worker processes of ~150 MB each. Nothing here uses server-side jobs, so I turned it off with `MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false` instead of raising the memory limit.
- **MLflow rejected requests from inside the cluster.** Newer MLflow checks the `Host` header, and the defaults don't include `mlflow.mlops:5000`. I set `MLFLOW_SERVER_ALLOWED_HOSTS` to the service names and localhost.
- **Time-slicing shares compute, not memory.** Two pods on one T4 both see all 16 GB. vLLM grabs its share of GPU memory up front, so I dropped `--gpu-memory-utilization` from 0.85 to 0.45 to leave room for a training run next to it.
- **The T4 has no bfloat16.** Training uses fp16 base weights, fp32 adapter weights and autocast, the same reason vLLM runs with `--dtype=half`.
- **Every MLOps run waits for an approval.** It runs in the `k8s` GitHub environment, so it needs a reviewer like a Terraform apply. That's what I want for `promote` and `rollback`, but it's friction for `drift`.

### Trade-offs

- **MLflow on SQLite and an `emptyDir`** The registry, runs and adapters are gone if the pod restarts. In a real setup it would be Postgres (RDS) for the backend and S3 for artifacts. For a cluster I destroy after each session, it's not worth paying for.
- **GitHub Actions as the orchestrator** No Kubeflow, Argo or Airflow. Each step is one Job, and the workflow gives me OIDC auth, logs, a summary and an approval for free. It doesn't scale to a real pipeline with many steps, but this loop doesn't need one.
- **Training on the serving GPU** One T4 for both is cheap, but time-slicing has no memory isolation, so a training run can starve vLLM. In production training would get its own node group, ideally spot.
- **A polling sidecar** It reconciles every 15 seconds instead of reacting to a registry webhook. Simpler, and the delay doesn't matter here. The gate waits until vLLM actually serves the right version before it sends a single request.
- **A small eval set** 200 messages means one wrong answer moves accuracy by 0.005. That's why the gate allows a 0.02 drop instead of asking for strictly better.
- **Drift from replayed files** The check replays a file instead of sampling live traffic, because there is no live traffic. The checks themselves work without labels, so the same code could run on a sample of real requests.
- **No auth on MLflow** It's only reachable inside the cluster or through `kubectl port-forward`, same as Grafana and Prometheus.

To look at it yourself, add the MLflow port-forward to the ones above:

```bash
kubectl -n mlops port-forward svc/mlflow 5000:5000
```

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
    gpu.tf          GPU node group, GPU Operator (with time-slicing), vLLM and monitoring releases
    mlops.tf        MLflow release
    charts/vllm/    small local chart for vLLM, with LoRA and the adapter-sync sidecar
    charts/mlflow/  small local chart for the MLflow server
mlops/              training, gate, promote, rollback and drift code, data, Job templates
docs/img/           screenshots of the GPU demo and the MLOps loop
.github/workflows/  PR checks and plans, apply, k8s apply, destroy, MLOps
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
