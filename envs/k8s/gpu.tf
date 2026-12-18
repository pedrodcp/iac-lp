resource "helm_release" "kube_prometheus_stack" {
  name             = "kube-prometheus-stack"
  repository       = "https://prometheus-community.github.io/helm-charts"
  chart            = "kube-prometheus-stack"
  version          = "94.5.0"
  namespace        = "monitoring"
  create_namespace = true
  timeout          = 600

  values = [yamlencode({
    alertmanager = { enabled = false }

    kubeEtcd              = { enabled = false }
    kubeScheduler         = { enabled = false }
    kubeControllerManager = { enabled = false }
    kubeProxy             = { enabled = false }

    prometheus = {
      prometheusSpec = {
        serviceMonitorSelectorNilUsesHelmValues = false
        podMonitorSelectorNilUsesHelmValues     = false
        retention                               = "24h"
        resources = {
          requests = { cpu = "100m", memory = "400Mi" }
        }
        # no storageSpec so no EBS volume is created
      }
    }

    grafana = {
      persistence = { enabled = false }
      dashboardProviders = {
        "dashboardproviders.yaml" = {
          apiVersion = 1
          providers = [{
            name            = "gpu"
            orgId           = 1
            folder          = "GPU"
            type            = "file"
            disableDeletion = false
            options         = { path = "/var/lib/grafana/dashboards/gpu" }
          }]
        }
      }
      dashboards = {
        gpu = {
          # dashboard from the same dcgm-exporter version the GPU Operator ships
          dcgm = {
            url = "https://raw.githubusercontent.com/NVIDIA/dcgm-exporter/4.9.0/grafana/dcgm-exporter-dashboard.json"
          }
        }
      }
    }
  })]

  depends_on = [module.eks]
}
locals {
  gpu_node_groups = {
    gpu = {
      ami_type       = "AL2023_x86_64_NVIDIA"
      instance_types = var.gpu_instance_types
      capacity_type  = var.gpu_capacity_type

      # desired_size is only read when the group is created.
      min_size     = 0
      max_size     = 1
      desired_size = 1

      iam_role_name            = "${local.name}-gpu-node"
      iam_role_use_name_prefix = false

      enable_monitoring = false

      labels = {
        "iac-lp/pool" = "gpu"
      }

      taints = {
        gpu = {
          key    = "nvidia.com/gpu"
          value  = "true"
          effect = "NO_SCHEDULE"
        }
      }

      block_device_mappings = {
        xvda = {
          device_name = "/dev/xvda"
          ebs = {
            volume_size           = 100
            volume_type           = "gp3"
            encrypted             = true
            delete_on_termination = true
          }
        }
      }
    }
  }
}
resource "helm_release" "gpu_operator" {
  name             = "gpu-operator"
  repository       = "https://helm.ngc.nvidia.com/nvidia"
  chart            = "gpu-operator"
  version          = "v26.7.3"
  namespace        = "gpu-operator"
  create_namespace = true
  timeout          = 600

  values = [yamlencode({
    driver  = { enabled = false }
    toolkit = { enabled = false }

    migManager              = { enabled = false }
    vgpuDeviceManager       = { enabled = false }
    vfioManager             = { enabled = false }
    sandboxDevicePlugin     = { enabled = false }
    kataSandboxDevicePlugin = { enabled = false }
    ccManager               = { enabled = false }

    dcgmExporter = {
      serviceMonitor = {
        enabled  = true
        interval = "15s"
      }
    }

    # time slicing configMap. Training and vllm share the one gpu.
    devicePlugin = {
      config = {
        create  = true
        name    = "time-slicing-config"
        default = "any"
        data = {
          any = yamlencode({
            version = "v1"
            flags   = { migStrategy = "none" }
            sharing = {
              timeSlicing = {
                resources = [{ name = "nvidia.com/gpu", replicas = 2 }]
              }
            }
          })
        }
      }
    }
  })]

  depends_on = [helm_release.kube_prometheus_stack]
}

resource "helm_release" "vllm" {
  name             = "vllm"
  chart            = "${path.module}/charts/vllm"
  namespace        = "inference"
  create_namespace = true

  # timeout for image pull and model download
  timeout = 1800

  depends_on = [helm_release.gpu_operator]
}
