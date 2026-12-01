.PHONY: install
install:
	pip install -r requirements.txt

.PHONY: install-dev
install-dev: install
	pip install -r requirements-dev.txt
	pip install -e .

.PHONY: fmt
fmt:
	isort .
	black .
	ruff check --fix azchaosaws/ tests/

.PHONY: fmt-check
fmt-check:
	isort --check-only --diff .
	black --check .

.PHONY: lint
lint:
	ruff check azchaosaws/ tests/

.PHONY: test
test:
	pytest

.PHONY: integration-test
# Mutates real (dedicated, zero-cost) AWS resources. Requires Node.js and explicit
# AWS_PROFILE + AWS_REGION. Example:
#   AWS_PROFILE=sandbox AWS_REGION=ap-southeast-1 make integration-test
integration-test:
	AZCT_INTEGRATION=1 pytest -m integration --no-cov tests/integration

.PHONY: build
build: install-dev
	python setup.py bdist_wheel