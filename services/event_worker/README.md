# Event worker

Optional SQS consumer that persists an event lake and materializes online
features. It reuses the same feature contract as the API and only acknowledges
a message after the configured sinks and database write succeed.

The worker is disabled in the local quick start. To use it, configure
`DATABASE_URL`, `EVENT_QUEUE_URL`, `EVENTS_BUCKET`, and
`FEATURES_TABLE_NAME` through the environment, then run:

```bash
python -m services.event_worker.entrypoint
```

Cloud credentials must come from the runtime environment or a secret manager;
never place them in a repository or `.env` committed to source control.
