COMPOSE := docker compose
# Where the release workflow publishes the images
IMAGE_PREFIX ?= ghcr.io/highbrow-228/

.PHONY: up down logs lint format test deploy rollback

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

deploy:
	IMAGE_PREFIX=$(IMAGE_PREFIX) sh docker/release.sh deploy $(TAG)

rollback:
	IMAGE_PREFIX=$(IMAGE_PREFIX) sh docker/release.sh rollback $(TAG)
