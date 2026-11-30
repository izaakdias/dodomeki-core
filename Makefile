.PHONY: install dev worker test test-ml lint train-synthetic sdk-node-build terraform-validate

install:
	python -m pip install -e '.[dev,ml,ops]'

dev:
	uvicorn services.api.app.main:app --reload

worker:
	python -m services.event_worker.entrypoint

test:
	pytest -q

test-ml:
	python -m ml.churn.train --dataset /tmp/dodomeki-synthetic.csv --artifacts /tmp/dodomeki-model

train-synthetic:
	python -m ml.churn.train --dataset artifacts/churn/synthetic.csv --artifacts artifacts/churn/model

lint:
	ruff check ml services scripts tests packages/sdk-python/src

sdk-node-build:
	npm ci --prefix packages/sdk-node
	npm run build --prefix packages/sdk-node

terraform-validate:
	terraform fmt -check -recursive infrastructure/terraform
	terraform -chdir=infrastructure/terraform init -backend=false
	terraform -chdir=infrastructure/terraform validate
