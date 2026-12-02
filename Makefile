PYTHON      ?= python3
CONSTRAINTS ?= -c constraints.txt
BIN         := .venv/bin

.DEFAULT_GOAL := help
.PHONY: help install db-up db-down db-reset data test lint fmt app check eval-oracle

help: ## Show this help
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

install: ## Create .venv (Python 3.10+) and install the project with dev tools
	@$(PYTHON) -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else "Python 3.10+ is required. Try: make install PYTHON=python3.12")'
	$(PYTHON) -m venv .venv
	$(BIN)/pip install --upgrade pip
	$(BIN)/pip install $(CONSTRAINTS) -e ".[dev]"
	@test -f .env || { cp .env.example .env && echo "Created .env from .env.example (add OPENAI_API_KEY)"; }

db-up: ## Start PostgreSQL in Docker and wait until it is healthy
	docker compose up -d --wait

db-down: ## Stop PostgreSQL (data is kept in the Docker volume)
	docker compose down

db-reset: ## Stop PostgreSQL AND delete its data volume
	docker compose down -v

data: ## Download ClassicModels, load it, create the read-only role
	$(BIN)/nl2sql data load

test: ## Run the tests (database tests are skipped if PostgreSQL is not up)
	$(BIN)/python -m pytest

lint: ## Lint and check formatting
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

fmt: ## Format and auto-fix lint issues
	$(BIN)/ruff format .
	$(BIN)/ruff check --fix .

app: ## Run the chat app at http://localhost:8501
	$(BIN)/streamlit run app/streamlit_app.py

check: lint test ## Lint and test

eval-oracle: ## Test the evaluation harness offline (gold SQL must score 100%)
	$(BIN)/nl2sql eval run --oracle
