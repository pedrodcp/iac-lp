# iac-lp

AWS infrastructure in Terraform, delivered by GitHub Actions the way I'd want it at work: every change goes through a pull request, CI posts the plan, and nothing touches AWS without a short-lived OIDC role.

It's a test/learning project to refresh terraform and cloud concepts, so it runs on a personal account (free tier with some credits). But the pipeline is the real thing.

## What's in it

- **3 environments:** `dev` and `staging` (VPC + EC2) and `k8s` (VPC + EKS cluster with an app deployed through Helm).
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

## Layout

```
bootstrap/          OIDC provider, plan and apply roles
modules/
  network/          VPC, internet gateway, public subnets in 2 AZs, locked-down default SG
  compute/          Amazon Linux 2023 instances: IMDSv2 required, encrypted gp3, egress-only SG
envs/
  dev/              10.0.0.0/16, 1 instance
  staging/          10.1.0.0/16, 2 instances
  k8s/              10.2.0.0/16, EKS 1.37, 1-2 c7i-flex.large nodes, podinfo via helm_release
.github/workflows/  PR checks and plans, apply, k8s apply, destroy
```

## Trade-offs I made on purpose

This runs on my own money (free tier credits), so some production defaults are off. Each one is a skipped Checkov check with a reason, not something I missed.

- **Public subnets, no NAT gateway** Because a NAT gateway bills by the hour even when it's not in use.
- **Public EKS endpoint** GitHub-hosted runners don't have fixed IPs. In a real setup I'd use self-hosted runners inside the VPC and a private endpoint.
- **No control-plane logs, no KMS secrets encryption, no VPC flow logs, no detailed monitoring** They all cost money and add nothing to a cluster that runs podinfo.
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

To use `kubectl` after `k8s` is applied, set `admin_principal_arn` in `envs/k8s/variables.tf` to the role you sign in with, then run the command from the `configure_kubectl` output. I sign in with `aws login` instead of keeping long-lived access keys on my laptop:

```bash
aws eks update-kubeconfig --name iac-lp-k8s --region eu-north-1
```
