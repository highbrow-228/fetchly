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

# Under sudo the SSH key and the git config are still those of the caller
GIT := $(if $(SUDO_USER),sudo -u $(SUDO_USER) -H git,git)

# Names the images of the newest commit of main on GitHub with a version
# the tag is what the version workflow waits for
packages:
	@echo "$(VERSION)" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$$' || \
		{ echo "VERSION is not set: make packages VERSION=v1.2.0" >&2; exit 2; }
	$(GIT) fetch origin main
	@$(GIT) log -1 --format='$(VERSION) will name %h %s' FETCH_HEAD
	$(GIT) tag $(VERSION) FETCH_HEAD
	@# A tag left here after a failed push would refuse the next try
	$(GIT) push origin $(VERSION) || { $(GIT) tag -d $(VERSION); exit 1; }

release:
	@# A version that GitHub does not know yet is published first
	@if echo "$(VERSION)" | grep -Eq '^v[0-9]+\.[0-9]+\.[0-9]+$$' && \
		! $(GIT) ls-remote --exit-code --tags origin \
			refs/tags/$(VERSION) >/dev/null; then \
		$(MAKE) --no-print-directory packages VERSION=$(VERSION); \
	fi
	IMAGE_PREFIX=$(IMAGE_PREFIX) sh docker/release.sh release $(VERSION)

rollback:
	IMAGE_PREFIX=$(IMAGE_PREFIX) sh docker/release.sh rollback $(VERSION)
