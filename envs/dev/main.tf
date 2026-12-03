provider "aws" {
  region = var.region

  default_tags {
    tags = {
      Project     = "iac-lp"
      Environment = "dev"
      ManagedBy   = "terraform"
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

resource "aws_security_group" "extra" {
  description = "Manual creation test"
  egress = [{
    cidr_blocks      = ["0.0.0.0/0"]
    description      = ""
    from_port        = 0
    ipv6_cidr_blocks = []
    prefix_list_ids  = []
    protocol         = "-1"
    security_groups  = []
    self             = false
    to_port          = 0
  }]
  name                   = "manual-sg"
  vpc_id                 = module.network.vpc_id
}

moved {
  from = module.compute
  to = module.app
}