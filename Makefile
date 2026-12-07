.PHONY: install check lint test live build deploy demo

install:            ## dev install
	pip install -e ".[dev]"

lint:
	ruff check src tests scripts
	ruff format --check src tests scripts
	mypy

test:               ## unit tests, portals mocked
	pytest --cov

live:               ## smoke tests against the real portals (run from India)
	pytest -m live -v

check: lint test

demo:               ## map the API in the bundled synthetic capture
	python scripts/make_demo_har.py
	govportal har analyze examples/ecourts-cnr-demo.har -o examples/ecourts-cnr-demo.api-map.md

build:
	sam validate --lint
	sam build

deploy: build       ## needs AWS credentials and the /govportal/session-key parameter
	sam deploy
