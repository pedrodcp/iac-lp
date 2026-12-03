variable "name" {
  description = "Name prefix for all network resources"
  type        = string
}

variable "cidr" {
  description = "VPC CIDR block"
  type        = string
}

variable "public_subnets" {
  description = "Map of availability zone => subnet CIDR"
  type        = map(string)
}
