# Security

iac-lp is a personal learning project. It builds short-lived dev, staging and EKS environments in one AWS account, and has no production users. Reports are still welcome.

## Reporting a problem

Please don't open a public issue for a security problem. Use GitHub's private reporting instead: go to the **Security** tab of this repository and click **Report a vulnerability**. Only the maintainer can see the report.

Please include what you found, how to reproduce it, and which commit you looked at. I'll reply within a week.

## What counts

- A way for a pull request, a fork or a workflow to get AWS credentials it should not have, or to run `apply` or `destroy` without approval.
- An IAM policy or OIDC trust policy in `bootstrap/` that allows more than it should.
- Secrets or personal data in the code, the history, workflow logs or plan comments on pull requests.
- Kubernetes settings in `envs/k8s/` that expose a service or credentials outside the cluster.

## Supported versions

Only the latest commit on `main`.
