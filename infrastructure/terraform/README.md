# Terraform templates

Generic AWS infrastructure templates for the optional cloud adapters. The
configuration is designed to support S3 event storage, SQS/DLQ processing,
DynamoDB online features, Cognito, CloudWatch, IAM roles, and an opt-in RDS
PostgreSQL database.

This directory is intentionally configuration-only. It contains no backend
state, plan, account identifier, or environment credentials. Create a separate
state backend and a local, untracked `*.tfvars` file for each environment.

## Validate without creating resources

```bash
terraform init -backend=false
terraform fmt -check -recursive
terraform validate
```

Start from one of the `*.tfvars.example` files, replace every placeholder, and
review the plan before applying. Keep cloud credentials in the provider's
credential chain or a secret manager. Do not commit `*.tfvars`, `*.tfstate`,
plans, ARNs containing account data, or secret values.

The application itself remains usable with SQLite and inline processing, so
cloud provisioning is not required for local development or tests.
