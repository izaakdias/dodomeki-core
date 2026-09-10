output "vpc_id" {
  value = aws_vpc.production.id
}

output "private_subnet_ids" {
  value = [for key in sort(keys(aws_subnet.private)) : aws_subnet.private[key].id]
}

output "availability_zones" {
  value = local.availability_zones
}
