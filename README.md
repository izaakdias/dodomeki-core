# Dodomeki Core

[![ci](https://github.com/izaakdias/dodomeki-core/actions/workflows/ci.yml/badge.svg)](https://github.com/izaakdias/dodomeki-core/actions/workflows/ci.yml)

Open-source, AWS-optional machine-learning infrastructure for SaaS products.

Dodomeki Core turns product events into explainable predictions and actions
while keeping the boundary between heuristics, trained models, and managed
inference explicit. This repository is the sanitized backend/ML extraction of
the Dodomeki project, prepared for study, review, and independent extension.

## What is implemented

- FastAPI control plane with Pydantic contracts and SQLAlchemy persistence;
- workspace-scoped API keys, membership checks, quotas, payload limits, and
  server-derived tenant isolation;
- idempotent event ingestion, batch processing, feature snapshots, and
  feedback/outcome capture;
- explainable baselines for churn, conversion, LTV, anomaly detection,
  next-best-action, ranking, and matching;
- a temporal training/evaluation pipeline with reproducible synthetic data,
  model manifests, promotion gates, and optional XGBoost;
- a portable SageMaker-compatible inference handler with a baseline fallback;
- optional SQS, S3, DynamoDB, Cognito, Stripe, and webhook adapters;
- HMAC-signed webhook delivery with retries and SSRF-aware destination checks;
- Python and Node.js SDKs with retry and event idempotency support;
- Alembic migrations, AWS Terraform modules, and focused contract/integration
  tests.

Every prediction carries a model/runtime version, an engine state, reasons,
and a timestamp. A model being available is not treated as proof that it is
personalized or production-ready.

## Scope of this public extraction

The source on the development volume also contained a dashboard, local
dependencies, databases, deployment archives, Terraform state, plans, and
environment-specific runbooks. They are intentionally excluded here. This
repository contains the reusable MLaaS core, SDKs, tests, documentation, and
generic infrastructure templates; it does not claim that a live AWS endpoint
is currently running.

No credentials, API keys, customer data, production URLs, AWS account IDs, or
generated model/database artifacts belong in this repository. Use environment
variables or a secret manager for runtime configuration.

## Quick start

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev,ml,ops]'
cp .env.example .env
uvicorn services.api.app.main:app --reload
```

The API is available at <http://localhost:8000> and its OpenAPI document at
<http://localhost:8000/docs>. The default API key is deliberately local-only:

```bash
curl -X POST http://localhost:8000/v1/events \
  -H 'content-type: application/json' \
  -H 'x-api-key: dev_workspace_key' \
  -d '{"user_id":"usr_demo","event":"login","properties":{}}'

curl http://localhost:8000/v1/predict/churn/usr_demo \
  -H 'x-api-key: dev_workspace_key'
```

Run the checks with:

```bash
make lint
make test
make test-ml
```

## Train and inspect a synthetic model

The training command creates a reproducible dataset when the input does not
exist, performs a temporal split, evaluates the candidate, and writes an
artifact plus a registry manifest to an ignored directory:

```bash
python -m services.ml_worker.training_job \
  --dataset /tmp/dodomeki-synthetic.csv \
  --artifacts /tmp/dodomeki-model
```

Synthetic metrics validate the pipeline only; they do not demonstrate
generalization to a real customer or domain.

## Repository map

```text
services/api/                 FastAPI control plane and contracts
services/event_worker/        optional SQS/event materialization worker
services/ml_worker/           training and promotion orchestration
services/sagemaker/           portable inference contract
services/webhook_worker/      signed delivery and retry worker
services/cloud/               AWS/Stripe adapters
services/integrations/        server-side event connectors
ml/                           features, baselines, metrics, and training
packages/sdk-python/          Python client
packages/sdk-node/            TypeScript client
migrations/                   Alembic revisions
infrastructure/terraform/    generic AWS infrastructure templates
docs/                         architecture, data, privacy, and model notes
tests/                        contract and integration coverage
```

## Cloud mode

The API works locally with SQLite and inline processing. PostgreSQL, SQS, S3,
DynamoDB, Cognito, Stripe, and SageMaker are opt-in adapters. Configure them
through environment variables and provision them only from a reviewed,
separate state file. The checked-in Terraform examples contain placeholders;
never commit `*.tfvars`, state files, plans, or secret contents.

## Responsible use

The baselines are decision-support components. They should not be used as the
sole basis for employment, credit, housing, medical, insurance, or other
high-impact decisions. Review [MODEL_READINESS.md](docs/MODEL_READINESS.md)
and add your own privacy and data-retention policy before connecting real data.

## License

MIT. See [LICENSE](LICENSE).
