# Fetchly

Telegram bot for group chats: `gateway` takes a webhook update, finds links and
queues them in a Redis stream; `worker` downloads the media with yt-dlp or
gallery-dl and sends it as a reply. Python 3.12, aiogram, Redis Streams,
Postgres, Telethon. The README is in Ukrainian and describes operation.

## Commands

```sh
uv sync
make format   # isort, then black
make lint     # isort, black, ruff, mypy --strict
make test     # unit tests, no Docker
```

Integration tests need throwaway Redis and Postgres, see "Розробка" in the
README. They wipe both stores and refuse the ports of the running stack.

`make up`, `make down`, `make release` and `make rollback` act on the running
stack. Do not run them to try a change. `make packages` pushes a version tag
to GitHub, only the user runs it.

## Layout

`src/fetchly/`, lower rows import only from the rows above them
(`tests/test_import_direction.py` fails otherwise):

| Package | Holds |
|---|---|
| `domain` | shared enums, `LogEvent`, the link digest |
| `platforms`, `config.py` | one class per platform; `Settings` |
| `telemetry`, `queue`, `ratelimit`, `links` | logs and metrics, the stream, limits, link parsing |
| `db`, `cache` | Postgres repositories and migrations, the `file_id` cache |
| `extractors`, `materials`, `fallback` | the tools, material kinds, helper bots |
| `resources.py` | opens and closes what both services share |
| `gateway`, `worker` | the two services, each with `__main__.py` |

In a package: `models.py` for Pydantic models, `enums.py`, `errors.py`,
`config.py` for its settings, `texts.py` for what the bot says,
`endpoints.py` for HTTP routes.

## What must not change without a decision

- Redis key and stream names, the fields of `Job`, the cache format `v2`:
  the running stack holds data in them
- The database schema changes only through a new Alembic migration that
  still works with the previous release, `make rollback` does not undo it
- Names of environment variables, metrics, log events and HTTP routes
- Bot texts, the order "reaction, then queue", retries, the extractor order
- No links, message texts, tokens or sessions in log lines. Links are kept
  only in `job_events`, which expires
- The worker upgrades yt-dlp and gallery-dl on every start, on purpose

## Conventions

- Whatever the service can do is an HTTP endpoint on the telemetry port, not
  a CLI script or a Makefile target. One that changes state or shows chats
  and links requires `ADMIN_TOKEN`
- `.env` holds secrets and what names this installation; other values are
  defaults in a settings class
- A pipeline step is one log line with a `snake_case` event name. The
  worker copies the events of an attempt into `job_events`
- Everything about one platform lives in its class in `platforms/`
- 79 columns, `Optional[X]`, `StrEnum` with `match`, comments in English
  that say why
- Conventional Commits, one logical change with its tests per commit
- A fix comes with a test that fails without it
