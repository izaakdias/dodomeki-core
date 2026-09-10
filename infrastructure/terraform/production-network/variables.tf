variable "project_name" {
  type    = string
  default = "predictive"
}

variable "aws_region" {
  type    = string
  default = "sa-east-1"
}

variable "vpc_cidr" {
  type    = string
  default = "10.42.0.0/16"
}

variable "private_subnet_cidrs" {
  type    = list(string)
  default = ["10.42.16.0/20", "10.42.32.0/20"]

  validation {
    condition     = length(var.private_subnet_cidrs) >= 2
    error_message = "Production requires at least two private subnet CIDRs."
  }
}
