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