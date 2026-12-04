provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "iac-lp"
      Environment = "dev"
      ManagedBy   = "terraform-gh"
    }
  }
}

module "network" {
  source = "../../modules/network"

  name = "iac-lp-dev"
  cidr = "10.0.0.0/16"
  public_subnets = {
    "${var.region}a" = "10.0.1.0/24"
    "${var.region}b" = "10.0.2.0/24"
  }
}

module "app" {
  source = "../../modules/compute"

  name           = "iac-lp-dev"
  vpc_id         = module.network.vpc_id
  subnet_ids     = module.network.public_subnet_ids
  instance_count = 1
}

moved {
  from = module.compute
  to   = module.app
}

removed {
  from = aws_security_group.extra

  lifecycle {
    destroy = false
  }
}