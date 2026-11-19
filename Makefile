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

.PHONY: build
build: install-dev
	python setup.py bdist_wheel