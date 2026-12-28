COMPOSE := docker compose

.PHONY: up down logs lint

up:
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f --tail=100

lint:
	uv run black --check src
	uv run ruff check .
	uv run mypy
