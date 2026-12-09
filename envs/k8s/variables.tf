variable "region" {
  description = "AWS region to deploy into"
  type        = string
  default     = "eu-north-1"
}

variable "admin_principal_arn" {
  description = "Your own IAM user or role ARN, for local kubectl access"
  type        = string
  default     = "arn:aws:iam::056164770059:user/terraform"
}

variable "console_principal_arn" {
  description = "Role used in the AWS console, for viewing Kubernetes resources"
  type        = string
  default     = "arn:aws:iam::056164770059:role/managed/AccountFullAccessRole"
}

variable "gpu_instance_types" {
  description = "Spot instance types for the GPU node group."
  type        = list(string)
  default     = ["g4dn.xlarge", "g4dn.2xlarge"]
}

variable "gpu_capacity_type" {
  description = "SPOT for demos. Switch to ON_DEMAND if spot capacity is not available. (this switch changes the node groups)"
  type        = string
  default     = "SPOT"

  validation {
    condition     = contains(["SPOT", "ON_DEMAND"], var.gpu_capacity_type)
    error_message = "gpu_capacity_type must be SPOT or ON_DEMAND."
  }
}