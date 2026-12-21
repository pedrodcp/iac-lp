locals {
  mlflow_bucket   = "iac-lp-mlflow-${local.account_id}-${var.region}"
  mlflow_role_arn = "arn:aws:iam::${local.account_id}:role/iac-lp-mlflow"
}

# bind iac-lp-mlflow role to the mlflow SA
resource "aws_eks_pod_identity_association" "mlflow" {
  cluster_name    = module.eks.cluster_name
  namespace       = "mlops"
  service_account = "mlflow"
  role_arn        = local.mlflow_role_arn
}
resource "helm_release" "mlflow" {
  name             = "mlflow"
  chart            = "${path.module}/charts/mlflow"
  namespace        = "mlops"
  create_namespace = true
  timeout          = 600

  values = [yamlencode({
    serviceAccount = "mlflow"
    artifacts      = { bucket = local.mlflow_bucket }
    aws            = { region = var.region }
  })]

  depends_on = [module.eks, aws_eks_pod_identity_association.mlflow]
}
