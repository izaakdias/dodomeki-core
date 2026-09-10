# Python SDK

Typed-enough Python client for the local or deployed Dodomeki Core API. The
default base URL is `http://localhost:8000`; pass `base_url` explicitly for
another environment.

```bash
pip install -e packages/sdk-python
```

```python
from predictive_sdk import PredictiveClient

with PredictiveClient(
    api_key="dev_workspace_key",
    base_url="http://localhost:8000",
) as predictive:
    predictive.track(user_id="usr_demo", event="login", event_id="evt_demo_1")
    prediction = predictive.predict_churn("usr_demo")
```

The SDK includes event batching, identity, prediction, ranking, matching,
outcomes, retry with backoff, and idempotent event calls.
