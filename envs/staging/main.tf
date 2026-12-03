provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "iac-lp"
      Environment = "staging"
      ManagedBy   = "terraform"
    }
  }
}

module "network" {
  source = "../../modules/network"

  name = "iac-lp-staging"
  cidr = "10.1.0.0/16"
  public_subnets = {
    "${var.region}a" = "10.1.1.0/24"
    "${var.region}b" = "10.1.2.0/24"
  }
}

module "compute" {
  source = "../../modules/compute"

  name           = "iac-lp-staging"
  vpc_id         = module.network.vpc_id
  subnet_ids     = module.network.public_subnet_ids
  instance_count = 2
}