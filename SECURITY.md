# Security policy

Dodomeki Core handles event data, model outputs, credentials, and optional
cloud integrations. Treat the repository as public code:

- never commit `.env` files, API keys, tokens, passwords, private keys,
  customer payloads, databases, Terraform state, plans, or generated model
  artifacts;
- keep integration credentials in a runtime secret manager and pass only
  references/configuration to the application;
- use synthetic or redacted fixtures in tests;
- review tenant isolation, webhook URL validation, and model promotion gates
  before connecting real data;
- do not use the baseline predictors as the sole basis for high-impact
  decisions.

If you find a vulnerability, avoid posting exploit details in a public issue.
Use a private GitHub Security Advisory for the published repository or contact
the maintainer privately with reproduction steps and affected versions.
