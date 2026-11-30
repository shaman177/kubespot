.PHONY: check test lint up down

PYTHON ?= venv/bin/python

check: lint test
	@echo "All checks passed."

lint:
	$(PYTHON) -m ruff check .

test:
	$(PYTHON) -m pytest -q

up:
	docker compose up -d --build

down:
	docker compose down
