# Contributing

Contributions are welcome when they preserve the core's explicit contracts:
tenant boundaries, idempotent ingestion, explainable outputs, and a visible
distinction between baselines and trained models.

## Local checks

```bash
python -m pip install -e '.[dev,ml]'
make lint
make test
make test-ml
make sdk-node-build
```

Use small, focused changes. Add or update tests for behavior changes, keep
fixtures synthetic, and document any new runtime or data assumptions. Cloud
resources are optional; pull requests must not require access to a live AWS
account.

Before opening a pull request, inspect the diff for credentials, personal data,
local paths, generated files, and environment-specific endpoints.
