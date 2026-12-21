# durable storage for MLflow

data "aws_caller_identity" "current" {}
data "aws_region" "current" {}

locals {
  account_id    = data.aws_caller_identity.current.account_id
  mlflow_bucket = "iac-lp-mlflow-${local.account_id}-${data.aws_region.current.name}"
}

resource "aws_s3_bucket" "mlflow" {
  #checkov:skip=CKV_AWS_18:access logs need a second bucket, and one person uses this one
  #checkov:skip=CKV_AWS_144:cross-region replication would double the cost of a demo bucket
  #checkov:skip=CKV_AWS_145:SSE-S3 is enough for adapter files; a KMS key costs $1 a month
  #checkov:skip=CKV2_AWS_62:nothing needs to react to new objects
  bucket = local.mlflow_bucket
}

resource "aws_s3_bucket_public_access_block" "mlflow" {
  bucket = aws_s3_bucket.mlflow.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "mlflow" {
  bucket = aws_s3_bucket.mlflow.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "mlflow" {
  bucket = aws_s3_bucket.mlflow.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "mlflow" {
  bucket = aws_s3_bucket.mlflow.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "mlflow" {
  bucket = aws_s3_bucket.mlflow.id

  rule {
    id     = "old-versions"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days = 30
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.mlflow]
}

data "aws_iam_policy_document" "mlflow_tls_only" {
  statement {
    sid     = "DenyPlainHttp"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.mlflow.arn,
      "${aws_s3_bucket.mlflow.arn}/*",
    ]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "mlflow" {
  bucket = aws_s3_bucket.mlflow.id
  policy = data.aws_iam_policy_document.mlflow_tls_only.json

  depends_on = [aws_s3_bucket_public_access_block.mlflow]
}

# --- Role for the MLflow pod, used through EKS Pod Identity ---

data "aws_iam_policy_document" "mlflow_trust" {
  statement {
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }

    # Pod Identity tags every session with where the pod runs. Only the mlflow
    # service account in mlops on this cluster may use the role, even if
    # someone creates a second association for it.
    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/eks-cluster-name"
      values   = ["iac-lp-k8s"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/kubernetes-namespace"
      values   = ["mlops"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:RequestTag/kubernetes-service-account"
      values   = ["mlflow"]
    }
  }
}

resource "aws_iam_role" "mlflow" {
  name               = "iac-lp-mlflow"
  assume_role_policy = data.aws_iam_policy_document.mlflow_trust.json
}

data "aws_iam_policy_document" "mlflow_s3" {
  statement {
    sid       = "ListBucket"
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.mlflow.arn]
  }

  statement {
    sid = "Objects"
    actions = [
      "s3:GetObject",
      "s3:PutObject",
      "s3:DeleteObject",
      "s3:AbortMultipartUpload",
    ]
    resources = ["${aws_s3_bucket.mlflow.arn}/*"]
  }
}

resource "aws_iam_role_policy" "mlflow_s3" {
  name   = "s3"
  role   = aws_iam_role.mlflow.id
  policy = data.aws_iam_policy_document.mlflow_s3.json
}

# The apply role creates the Pod Identity association in envs/k8s
data "aws_iam_policy_document" "apply_pass_mlflow" {
  statement {
    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.mlflow.arn]

    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["pods.eks.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "apply_pass_mlflow" {
  name   = "pass-mlflow-role"
  role   = aws_iam_role.apply.id
  policy = data.aws_iam_policy_document.apply_pass_mlflow.json
}

output "mlflow_bucket" {
  value = aws_s3_bucket.mlflow.id
}

output "mlflow_role_arn" {
  value = aws_iam_role.mlflow.arn
}