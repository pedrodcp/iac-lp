# for the gpu demo let ec2 launch spot instances to host the gpu node group
resource "aws_iam_service_linked_role" "spot" {
  aws_service_name = "spot.amazonaws.com"
}