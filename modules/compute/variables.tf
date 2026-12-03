variable "name" {
  description = "Name prefix for the instances and security group"
  type        = string
}

variable "vpc_id" {
  description = "VPC to create the security group in"
  type        = string
}

variable "subnet_ids" {
  description = "Subnets to spread instances across"
  type        = list(string)
}

variable "instance_type" {
  description = "EC2 instance type"
  type        = string
  default     = "t3.micro"
}

variable "instance_count" {
  description = "Number of identical instances"
  type        = number
  default     = 1

  validation {
    condition     = var.instance_count >= 0 && var.instance_count <= 2
    error_message = "Keep instance_count between 0 and 2 to stay near the free tier."
  }
}