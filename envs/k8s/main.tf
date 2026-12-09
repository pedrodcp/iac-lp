provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "iac-lp"
      Environment = "k8s"
      ManagedBy   = "terraform"
    }
  }
}
provider "helm" {
  kubernetes = {
    host                   = module.eks.cluster_endpoint
    cluster_ca_certificate = base64decode(module.eks.cluster_certificate_authority_data)
    exec = {
      api_version = "client.authentication.k8s.io/v1beta1"
      command     = "aws"
      args        = ["eks", "get-token", "--cluster-name", module.eks.cluster_name, "--region", var.region]
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  name       = "iac-lp-k8s"
  account_id = data.aws_caller_identity.current.account_id
}

module "network" {
  source = "../../modules/network"

  name = local.name
  cidr = "10.2.0.0/16"
  public_subnets = {
    "${var.region}a" = "10.2.1.0/24"
    "${var.region}b" = "10.2.2.0/24"
  }
}

module "eks" {
  source  = "terraform-aws-modules/eks/aws"
  version = "~> 20.0"

  cluster_name    = local.name
  cluster_version = "1.37"

  vpc_id     = module.network.vpc_id
  subnet_ids = module.network.public_subnet_ids

  # public because gh runners have changing ips
  cluster_endpoint_public_access = true

  enable_irsa                  = false
  create_kms_key               = false
  enable_auto_mode_custom_tags = false
  cluster_encryption_config    = {}
  cluster_enabled_log_types    = []
  create_cloudwatch_log_group  = false

  # to match IAM permissions (iac-lp-k8s-*) match
  iam_role_name            = "${local.name}-cluster"
  iam_role_use_name_prefix = false

  enable_cluster_creator_admin_permissions = false

  access_entries = {
    ci_apply = {
      principal_arn = "arn:aws:iam::${local.account_id}:role/iac-lp-gha-apply"
      policy_associations = {
        admin = {
          policy_arn   = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
          access_scope = { type = "cluster" }
        }
      }
    }

    ci_plan = {
      principal_arn = "arn:aws:iam::${local.account_id}:role/iac-lp-gha-plan"
      policy_associations = {
        view = {
          policy_arn   = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSAdminViewPolicy"
          access_scope = { type = "cluster" }
        }
      }
    }

    me = {
      principal_arn = var.admin_principal_arn
      policy_associations = {
        admin = {
          policy_arn   = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSClusterAdminPolicy"
          access_scope = { type = "cluster" }
        }
      }
    }

    console = {
      principal_arn = var.console_principal_arn
      policy_associations = {
        view = {
          policy_arn   = "arn:aws:eks::aws:cluster-access-policy/AmazonEKSAdminViewPolicy"
          access_scope = { type = "cluster" }
        }
      }
    }
  }

  eks_managed_node_groups = merge({
    default = {
      ami_type          = "AL2023_x86_64_STANDARD"
      instance_types    = ["c7i-flex.large"]
      capacity_type     = "ON_DEMAND"
      enable_monitoring = false

      min_size     = 1
      max_size     = 2
      desired_size = 1

      iam_role_name            = "${local.name}-node"
      iam_role_use_name_prefix = false
    }
  }, local.gpu_node_groups)
}
