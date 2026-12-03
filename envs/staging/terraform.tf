terraform {
  backend "s3" {
    bucket       = "iac-lp-tfstate-056164770059-eu-north-1-an"
    key          = "iac-lp/staging/terraform.tfstate"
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

