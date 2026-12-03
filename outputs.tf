output "instance_hostname" {
  description = "Private DNS name of the EC2 instance"
  value       = aws_instance.free_tier.private_dns
}

output "instance_id" {
  description = "EC2 instance ID"
  value       = aws_instance.free_tier.id
}

output "public_ip" {
  description = "Public IP of the EC2 instance"
  value       = aws_instance.free_tier.public_ip
}