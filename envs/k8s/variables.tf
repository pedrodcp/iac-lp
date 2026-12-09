variable "region" {
  description = "AWS region to deploy into"
  type        = string
  default     = "eu-north-1"
}

variable "admin_principal_arn" {
  description = "Role I sign in with, in the console and with aws login. Gets cluster admin for kubectl and the console view."
  type        = string
  default     = "arn:aws:iam::056164770059:role/managed/AccountFullAccessRole"
}

variable "gpu_instance_types" {
  description = "Instance types for the GPU node group."
  type        = list(string)
  default     = ["g4dn.xlarge"]
}

variable "gpu_capacity_type" {
  description = "ON_DEMAND, because spot launches are blocked. Changing it replaces the GPU node group."
  type        = string
  default     = "ON_DEMAND"

  validation {
    condition     = contains(["SPOT", "ON_DEMAND"], var.gpu_capacity_type)
    error_message = "gpu_capacity_type must be SPOT or ON_DEMAND."
  }
}