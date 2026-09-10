# Public extraction scope

This repository is a deliberate extraction of the reusable Dodomeki core for
public analysis and study. It is not a dump of the development volume.

## Included

- FastAPI control plane, Pydantic contracts, persistence, migrations, and
  workspace isolation;
- event, webhook, and optional cloud adapters;
- feature engineering, explainable baselines, matching/ranking, synthetic
  data generation, training, evaluation, and model registry contracts;
- portable SageMaker inference and opt-in training launcher;
- Python/Node SDKs, tests, generic Terraform templates, and technical notes.

## Excluded deliberately

- dashboard source and visual assets;
- virtual environments, `node_modules`, caches, compiled output, and build
  archives;
- SQLite databases, datasets, model artifacts, ZIPs, plans, Terraform state,
  environment variable files, and deployment logs;
- account-specific production/staging runbooks, teardown scripts, live
  endpoints, domains, AWS account identifiers, and credentials.

## How to read implementation claims

Source code and passing tests support the local behavior described in the
documentation. The AWS, S3, SQS, DynamoDB, Cognito, Stripe, and SageMaker
modules demonstrate integration contracts and infrastructure templates; they
are not evidence that a live deployment is currently operating. Synthetic
model metrics validate the pipeline and should not be interpreted as customer
or production performance.

If a deployment needs to be recreated, use a fresh account, a separate state
backend, reviewed variables, and explicit secret-manager configuration.
