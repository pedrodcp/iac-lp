output "cluster_name" {
  description = "EKS cluster name"
  value       = module.eks.cluster_name
}

output "configure_kubectl" {
  description = "Command to point kubectl at the cluster"
  value       = "aws eks update-kubeconfig --name ${module.eks.cluster_name} --region ${var.region}"
}
output "demo_port_forwards" {
  description = "Commands to reach the demo services from my laptop"
  value = {
    vllm       = "kubectl -n inference port-forward svc/vllm 8000:8000"
    grafana    = "kubectl -n monitoring port-forward svc/kube-prometheus-stack-grafana 3000:80"
    prometheus = "kubectl -n monitoring port-forward svc/kube-prometheus-stack-prometheus 9090:9090"
    mlflow     = "kubectl -n mlops port-forward svc/mlflow 5000:5000"
  }
}