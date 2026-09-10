# ML worker

The ML worker runs the training contract outside the API process, writes an
immutable artifact and emits a registry manifest containing dataset, feature,
and evaluation metadata.

```bash
python -m services.ml_worker.training_job \
  --dataset /tmp/dodomeki-synthetic.csv \
  --artifacts /tmp/dodomeki-model
```

The optional launcher can submit an asynchronous SageMaker job when the
operator provides an explicit role, image, and S3 locations. Managed training
is intentionally opt-in; the local baseline remains the safe fallback when a
remote endpoint is unavailable.
