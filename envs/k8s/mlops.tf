resource "helm_release" "mlflow" {
  name             = "mlflow"
  chart            = "${path.module}/charts/mlflow"
  namespace        = "mlops"
  create_namespace = true
  timeout          = 600

  depends_on = [module.eks]
}
