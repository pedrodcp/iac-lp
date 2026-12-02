terraform {
  required_version = ">= 1.5"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.region
}

variable "region" {
  description = "AWS region to deploy into"
  type        = string
  default     = "us-east-1"
}

# Latest Amazon Linux 2023 AMI (free tier eligible)
data "aws_ami" "al2023" {
  most_recent = true
  owners      = ["amazon"]

  filter {
    name   = "name"
    values = ["al2023-ami-*-x86_64"]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_instance" "free_tier" {
  ami           = data.aws_ami.al2023.id
  instance_type = "t3.micro"

  # Standard credits avoid surprise charges from unlimited CPU bursting
  credit_specification {
    cpu_credits = "standard"
  }

  # Free tier includes up to 30 GB of EBS gp2/gp3 storage
  root_block_device {
    volume_size = 8
    volume_type = "gp3"
    encrypted   = true
  }

  # Enforce IMDSv2
  metadata_options {
    http_tokens = "required"
  }

  tags = {
    Name = "free-tier-t3-micro"
  }
}

output "instance_id" {
  value = aws_instance.free_tier.id
}

output "public_ip" {
  value = aws_instance.free_tier.public_ip
}
