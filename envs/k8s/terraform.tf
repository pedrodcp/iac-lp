terraform {
  backend "s3" {
    bucket       = "iac-lp-tfstate-056164770059-eu-north-1-an"
    key          = "iac-lp/k8s/terraform.tfstate"
    region       = "eu-north-1"
    encrypt      = true
    use_lockfile = true
  }

  required_version = ">= 1.10"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    helm = {
      source  = "hashicorp/helm"
      version = "~> 3.0"
    }
  }
}