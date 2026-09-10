# Node.js SDK

TypeScript client for the local or deployed Dodomeki Core API. The default
base URL is `http://localhost:8000`; pass `baseUrl` explicitly when connecting
to another environment.

```bash
npm ci
npm run build
```

```ts
import Predictive from "@predictive/sdk";

const predictive = new Predictive({
  apiKey: process.env.PREDICTIVE_API_KEY!,
  baseUrl: process.env.PREDICTIVE_API_URL ?? "http://localhost:8000",
});

await predictive.track({
  userId: "usr_demo",
  event: "login",
  eventId: "evt_demo_1",
});

const prediction = await predictive.predict.churn("usr_demo");
```

The SDK exposes event ingestion, identity, prediction, ranking, matching,
outcomes, retry, and idempotency helpers.
