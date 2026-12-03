variable "instance_name" {
  description = "Value for the EC2 instance's name tag"
  type        = string
  default     = "free-tier-t3-micro"
}

variable "instance_type" {
  description = "Target EC2 instance type"
  type        = string
  default     = "t3.micro"
}

variable "region" {
  description = "AWS region to deploy into"
  type        = string
  default     = "us-east-1"
}