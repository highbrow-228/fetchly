COMPOSE := docker compose

.PHONY: up down logs lint format test

up:
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

lint:
	uv run isort --check-only src tests
	uv run black --check src tests
	uv run ruff check .
	uv run mypy

format:
	uv run isort src tests
	uv run black src tests

test:
	uv run pytest
