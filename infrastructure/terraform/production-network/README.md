# Private network template

Optional network foundation for a deployment that needs private subnets,
egress controls, and database connectivity. The files are generic templates;
they do not reference a live account, state file, or environment.

Review CIDR ranges, route tables, security groups, NAT cost, and the state
backend with an operator before applying. Use a separate untracked variables
file and never commit credentials or Terraform state.
