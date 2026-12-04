resource "helm_release" "podinfo" {
  name             = "podinfo"
  repository       = "https://stefanprodan.github.io/podinfo"
  chart            = "podinfo"
  version          = "6.17.0"
  namespace        = "podinfo"
  create_namespace = true

  values = [yamlencode({
    replicaCount = 2
    resources = {
      requests = { cpu = "50m", memory = "64Mi" }
    }
  })]

  depends_on = [module.eks]
}