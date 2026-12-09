terraform {
  backend "s3" {
    bucket       = "iac-lp-tfstate-056164770059-eu-north-1-an"
    key          = "bootstrap/terraform.tfstate"
    region       = "eu-north-1"
    encrypt      = true
    use_lockfile = true
  }
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }

  required_version = ">= 1.10"
}

provider "aws" {
  region = "eu-north-1"
}

variable "state_bucket" {
  description = "Name of S3 bucket that stores the tfstate file"
  type        = string
}

resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]

  thumbprint_list = [
    "6938fd4d98bab03faadb97b34396831e3780aea1",
    "1c58a3a8518e8759bf075b76b750d4f2df264fcd",
  ]
}

# --- PLAN role: PRs only and read-only ---

data "aws_iam_policy_document" "plan_trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["${local.github_sub}:pull_request"]
    }
  }
}

resource "aws_iam_role" "plan" {
  name               = "iac-lp-gha-plan"
  assume_role_policy = data.aws_iam_policy_document.plan_trust.json
}

# Only the reads `terraform plan` makes for dev, staging and k8s, taken from
# CloudTrail. ReadOnlyAccess also allowed reading every S3 object and Lambda
# environment variables in the account, and any PR run gets this role,
# Dependabot's included. If a new resource type makes a PR plan fail with
# AccessDenied, add its Describe/List/Get actions here.
data "aws_iam_policy_document" "plan_read" {
  #checkov:skip=CKV_AWS_356:Describe, List and Get calls on resources whose ARNs are not known before plan
  statement {
    sid = "ResourceMetadata"
    actions = [
      "ec2:Describe*",
      "ec2:GetInstanceUefiData",
      "eks:Describe*",
      "eks:List*",
      "iam:Get*",
      "iam:List*",
    ]
    resources = ["*"]
  }

  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = ["arn:aws:s3:::${var.state_bucket}"]
  }

  statement {
    sid       = "StateRead"
    actions   = ["s3:GetObject"]
    resources = ["arn:aws:s3:::${var.state_bucket}/iac-lp/*"]
  }
}

resource "aws_iam_role_policy" "plan_read" {
  name   = "read"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.plan_read.json
}

# permission to write and delete the lock file
data "aws_iam_policy_document" "plan_lock" {
  statement {
    actions   = ["s3:PutObject", "s3:DeleteObject"]
    resources = ["arn:aws:s3:::${var.state_bucket}/iac-lp/*/terraform.tfstate.tflock"]
  }
}

resource "aws_iam_role_policy" "plan_lock" {
  name   = "state-lock"
  role   = aws_iam_role.plan.id
  policy = data.aws_iam_policy_document.plan_lock.json
}

# --- APPLY role: only for the dev, staging and k8s environments ---

data "aws_iam_policy_document" "apply_trust" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values = [
        "${local.github_sub}:environment:dev",
        "${local.github_sub}:environment:staging",
        "${local.github_sub}:environment:k8s",
      ]
    }
  }
}

resource "aws_iam_role" "apply" {
  name               = "iac-lp-gha-apply"
  assume_role_policy = data.aws_iam_policy_document.apply_trust.json

  # 2 hours, so a full k8s apply with the GPU node group fits in one session.
  # _apply.yml asks for the same length with role-duration-seconds.
  max_session_duration = 7200
}

resource "aws_iam_role_policy_attachment" "apply_ec2" {
  role       = aws_iam_role.apply.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEC2FullAccess"
}

data "aws_iam_policy_document" "apply_state" {
  statement {
    actions   = ["s3:ListBucket"]
    resources = ["arn:aws:s3:::${var.state_bucket}"]
  }

  statement {
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["arn:aws:s3:::${var.state_bucket}/iac-lp/*"]
  }
}

resource "aws_iam_role_policy" "apply_state" {
  name   = "state"
  role   = aws_iam_role.apply.id
  policy = data.aws_iam_policy_document.apply_state.json
}

output "plan_role_arn" {
  value = aws_iam_role.plan.arn
}

output "apply_role_arn" {
  value = aws_iam_role.apply.arn
}
locals {
  # Matches the repo's OIDC sub prefix (immutable subjects include owner and repo IDs)
  github_sub = "repo:pedrodcp@11666987/iac-lp@1474335799"
}

data "aws_iam_policy_document" "apply_eks" {
  #checkov:skip=CKV_AWS_111:eks:* and iam:CreateServiceLinkedRole need "*"; role names scoped below
  #checkov:skip=CKV_AWS_356:EKS cluster ARNs are not known before creation
  statement {
    sid       = "Eks"
    actions   = ["eks:*"]
    resources = ["*"]
  }

  statement {
    sid       = "IamRead"
    actions   = ["iam:Get*", "iam:List*"]
    resources = ["*"]
  }

  statement {
    sid = "ClusterAndNodeRoles"
    actions = [
      "iam:CreateRole",
      "iam:DeleteRole",
      "iam:TagRole",
      "iam:UntagRole",
      "iam:UpdateAssumeRolePolicy",
      # no iam:PutRolePolicy: with CreateRole it would allow writing an
      # admin inline policy on a new iac-lp-k8s-* role and assuming it
      "iam:PassRole",
    ]
    resources = ["arn:aws:iam::*:role/iac-lp-k8s-*"]
  }

  statement {
    sid       = "AttachOnlyEksPolicies"
    actions   = ["iam:AttachRolePolicy", "iam:DetachRolePolicy"]
    resources = ["arn:aws:iam::*:role/iac-lp-k8s-*"]

    condition {
      test     = "ArnLike"
      variable = "iam:PolicyARN"
      values = [
        "arn:aws:iam::aws:policy/AmazonEKS*",
        "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistry*",
      ]
    }
  }

  statement {
    sid       = "ServiceLinkedRoles"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["*"]

    condition {
      test     = "StringLike"
      variable = "iam:AWSServiceName"
      values   = ["eks.amazonaws.com", "eks-nodegroup.amazonaws.com", "autoscaling.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "apply_eks" {
  name   = "eks"
  role   = aws_iam_role.apply.id
  policy = data.aws_iam_policy_document.apply_eks.json
}
