COMPOSE := docker compose
# Where the release workflow publishes the images
IMAGE_PREFIX ?= ghcr.io/highbrow-228/

.PHONY: up down logs lint format test packages release rollback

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

# Names the images of the newest commit of main on GitHub with a version
# the tag is what the version workflow waits for
packages:
	@echo "$(VERSION)" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$$' || \
		{ echo "VERSION is not set: make packages VERSION=v1.2.0" >&2; exit 2; }
	git fetch origin main
	git tag $(VERSION) FETCH_HEAD
	@# A tag left here after a failed push would refuse the next try
	git push origin $(VERSION) || { git tag -d $(VERSION); exit 1; }

release:
	IMAGE_PREFIX=$(IMAGE_PREFIX) sh docker/release.sh release $(VERSION)

rollback:
	IMAGE_PREFIX=$(IMAGE_PREFIX) sh docker/release.sh rollback $(VERSION)
