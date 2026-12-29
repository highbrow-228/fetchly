# Standard library imports
import os
from pathlib import Path
from typing import Annotated, Literal, Optional, Self

# Third-party imports
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL

# Local imports
from fetchly.domain.enums import Platform

# Variables of earlier releases that are no longer read
# Starting with one of them set would silently run on another value
# with a renamed stream that means jobs left behind in the old one
_REMOVED_VARIABLES = (
    "QUEUE_STREAM",
    "QUEUE_DEAD_STREAM",
    "QUEUE_GROUP",
    "QUEUE_DELAYED",
    "GATEWAY_LOGOUT_MARKER",
    "GATEWAY_GONE_STATUSES",
    "FALLBACK_SESSION_KEY",
    "TELEMETRY_BEARER_PREFIX",
    "LINKS_HOSTS",
    "LINKS_POST_PATHS",
    "LINKS_SHORT_HOSTS",
    "LINKS_SHORT_PATH",
    "LINKS_FACEBOOK_PARAMS",
    "LINKS_FACEBOOK_QUERY_PATHS",
    "LINKS_YOUTUBE_PATH_PREFIXES",
    "MATERIALS_INSTAGRAM_STORY_PATH",
    "EXTRACTORS_YTDLP_EXTRACTORS",
    "EXTRACTORS_GALLERY_DL_MODULES",
    "EXTRACTORS_YTDLP_META_FILE",
    "EXTRACTORS_YTDLP_META_TEMPLATE",
    "EXTRACTORS_GALLERY_DL_EXIT_AUTH",
    "EXTRACTORS_SLIDESHOW_FILE_NAME",
    "EXTRACTORS_SLIDESHOW_ROUND_FILE_NAME",
)

# Names the logging module also accepts
_LOG_LEVEL_ALIASES = {"WARN": "WARNING", "FATAL": "CRITICAL"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        # A refused value would be printed with the secrets next to it
        hide_input_in_errors=True,
    )

    # Telegram
    bot_token: SecretStr = Field(description="Bot token from @BotFather")
    telegram_api_id: int = Field(
        description="Application id from https://my.telegram.org"
    )
    telegram_api_hash: SecretStr = Field(
        description="Application hash from https://my.telegram.org"
    )
    webhook_secret: SecretStr = Field(
        description=(
            "Secret Telegram sends with every update; updates without it are"
            " rejected"
        )
    )
    webhook_path: str = Field(
        default="/webhook",
        pattern=r"^/",
        description="Path of the gateway Telegram sends the updates to",
    )
    admin_token: SecretStr = Field(
        default=SecretStr(""),
        description=(
            "Secret the endpoints that change the service ask for, as"
            " `Authorization: Bearer <token>`; empty = they refuse everyone"
        ),
    )
    owner_id: int = Field(
        description="Telegram user id of the only person allowed to use /stats"
    )
    allowed_chats: Annotated[Optional[frozenset[int]], NoDecode] = Field(
        default=frozenset(),
        description=(
            "Chats the bot answers in; None (`*` in .env) = every chat; "
            "empty = only chats with the owner or a trusted user"
        ),
    )
    trusted_user_ids: Annotated[frozenset[int], NoDecode] = Field(
        default=frozenset(),
        description=(
            "Other accounts of the owner; used with owner_id when"
            " allowed_chats is empty"
        ),
    )
    telegram_request_timeout_seconds: int = Field(
        default=300,
        gt=0,
        description="Seconds to wait for one Bot API request before giving up",
    )
    telegram_retry_attempts: int = Field(
        default=3,
        ge=1,
        description=(
            "Tries per Bot API request when Telegram answers 429 (too many"
            " requests)"
        ),
    )

    # Network
    gateway_host: str = Field(
        default="gateway",
        description=(
            "Host name of the gateway service; the Bot API server sends"
            " updates to it"
        ),
    )
    gateway_port: int = Field(
        default=18080,
        ge=1,
        le=65535,
        description="Port the gateway receives Telegram updates on",
    )
    gateway_metrics_port: int = Field(
        default=19090,
        ge=1,
        le=65535,
        description="Port the gateway serves Prometheus metrics on",
    )
    gateway_shutdown_wait_seconds: int = Field(
        default=20,
        ge=0,
        description=(
            "Seconds a stopping gateway keeps handling the updates it has"
            " already taken from Telegram; stop_grace_period of the gateway"
            " in compose must be longer"
        ),
    )
    worker_metrics_port: int = Field(
        default=19091,
        ge=1,
        le=65535,
        description="Port a worker serves Prometheus metrics on",
    )
    bot_api_host: str = Field(
        default="bot-api",
        description="Host name of the local Telegram Bot API server",
    )
    bot_api_port: int = Field(
        default=18081,
        ge=1,
        le=65535,
        description="Port of the local Telegram Bot API server",
    )
    postgres_host: str = Field(default="postgres", description="Postgres host")
    postgres_port: int = Field(
        default=54329, ge=1, le=65535, description="Postgres port"
    )
    postgres_user: str = Field(default="fetchly", description="Postgres user")
    postgres_password: SecretStr = Field(description="Postgres password")
    postgres_db: str = Field(
        default="fetchly", description="Postgres database name"
    )
    partition_lock_id: int = Field(
        default=7_081_901,
        description=(
            "Postgres advisory lock that serializes partition DDL across"
            " workers; an arbitrary number no other user of the database"
            " takes"
        ),
    )
    redis_host: str = Field(default="redis", description="Redis host")
    redis_port: int = Field(
        default=63790, ge=1, le=65535, description="Redis port"
    )
    redis_password: SecretStr = Field(description="Redis password")
    redis_socket_timeout_margin_seconds: int = Field(
        default=5,
        ge=0,
        description=(
            "Seconds the Redis socket waits longer than the blocking queue"
            " read; the read must end on the server first, otherwise the"
            " client gives up on the socket"
        ),
    )

    # Intake limits
    user_rate_per_minute: int = Field(
        default=5,
        ge=1,
        description=(
            "Links one user may send per minute; links over the limit are"
            " ignored"
        ),
    )
    chat_rate_per_minute: int = Field(
        default=20,
        ge=1,
        description=(
            "Links one chat may send per minute; links over the limit are"
            " ignored"
        ),
    )
    max_links_per_message: int = Field(
        default=3,
        ge=1,
        description=(
            "How many links are taken from one message; the rest are ignored"
        ),
    )

    # Send limits
    send_rate_per_chat_per_minute: int = Field(
        default=20,
        ge=1,
        description=(
            "Messages the bot may send into one chat per minute; an album of N"
            " counts as N"
        ),
    )
    send_rate_global_per_second: int = Field(
        default=25,
        ge=1,
        description=(
            "Messages the bot may send per second in total, across all chats"
            " and workers"
        ),
    )

    # Media limits
    max_file_size_mb: int = Field(
        default=500,
        gt=0,
        description="Files larger than this many megabytes are not sent",
    )
    max_duration_seconds: int = Field(
        default=900,
        gt=0,
        description="Videos longer than this many seconds are not downloaded",
    )
    max_video_height: int = Field(
        default=1080,
        gt=0,
        description=(
            "Wanted video height in pixels: the best quality not taller than"
            " it is picked"
        ),
    )
    max_album_items: int = Field(
        default=40,
        ge=1,
        description=(
            "How many photos/videos are taken from one post; the rest are"
            " skipped"
        ),
    )

    # Worker
    worker_concurrency: int = Field(
        default=4,
        ge=1,
        description=(
            "How many jobs one worker container handles at the same time"
        ),
    )
    job_max_attempts: int = Field(
        default=4,
        ge=1,
        description=(
            "How many times a failing job is tried before it is dropped as"
            " dead"
        ),
    )
    job_claim_idle_seconds: int = Field(
        default=60,
        gt=0,
        description=(
            "A job whose worker is silent for this many seconds goes to"
            " another worker"
        ),
    )
    job_heartbeat_seconds: int = Field(
        default=15,
        gt=0,
        description=(
            "Every this many seconds a worker signals that it is still working"
            " on its job"
        ),
    )
    job_state_ttl_seconds: int = Field(
        default=86400,
        gt=0,
        description=(
            "Seconds the bot remembers how many links of one message are still"
            " in work"
        ),
    )
    queue_block_seconds: int = Field(
        default=5,
        ge=1,
        description=(
            "Seconds a worker waits for a new job before it looks for"
            " abandoned ones"
        ),
    )
    download_timeout_seconds: int = Field(
        default=300,
        gt=0,
        description=(
            "Seconds one yt-dlp / gallery-dl run may take before it is killed"
        ),
    )
    url_lock_ttl_seconds: int = Field(
        default=120,
        gt=0,
        description=(
            "Seconds the lock on a link lives without renewal; the lock"
            " keeps two workers from downloading the link at once, a"
            " running job renews it, so this is how long the link of a"
            " killed worker stays taken"
        ),
    )
    url_lock_wait_seconds: int = Field(
        default=330,
        gt=0,
        description=(
            "Seconds another worker waits for that lock before giving up"
        ),
    )
    cache_ttl_seconds: int = Field(
        default=604800,
        gt=0,
        description=(
            "Seconds a file_id stays cached in Redis; Postgres keeps it"
            " forever"
        ),
    )
    pause_base_seconds: int = Field(
        default=60,
        gt=0,
        description=(
            "Seconds a platform is paused after it rate-limits the bot;"
            " doubles on repeat"
        ),
    )
    pause_max_seconds: int = Field(
        default=3600, gt=0, description="Longest such pause, in seconds"
    )
    maintenance_interval_seconds: int = Field(
        default=21600,
        gt=0,
        description=(
            "Seconds between cleanup runs (new DB partitions, leftover temp"
            " files)"
        ),
    )

    job_events_retention_months: int = Field(
        default=1,
        ge=0,
        description=(
            "Whole calendar months of job events kept besides the current"
            " one; the events hold links and chat ids. An older partition"
            " is dropped for good by the first maintenance round of a"
            " month, so with 1 an event lives 28 to about 62 days. The"
            " default partition is never dropped; 0 = keep everything"
        ),
    )
    downloads_retention_months: int = Field(
        default=12,
        ge=0,
        description=(
            "Whole months of the download log kept besides the current one;"
            " older partitions are dropped for good; 0 = keep everything"
        ),
    )
    workdir_stale_seconds: int = Field(
        default=21600,
        gt=0,
        description=(
            "A download directory untouched for this many seconds belongs to"
            " a worker that was killed and is removed; no job may run that"
            " long, or its files go while it works"
        ),
    )

    # Helper bot
    helper_session: SecretStr = Field(
        default=SecretStr(""),
        description=(
            "Session of the Telegram account that writes to the helper bot;"
            " empty = off"
        ),
    )
    helper_bot: str = Field(
        default="uasaverbot",
        description=(
            "Username of the bot that is asked for links the bot could not"
            " download"
        ),
    )
    helper_bot_instagram: str = Field(
        default="instagramersbot",
        description=(
            "Username of the bot asked for Instagram links when helper_bot"
            " fails too; empty = nobody"
        ),
    )
    helper_bot_tiktok: str = Field(
        default="",
        description=(
            "Username of the bot asked for TikTok links when helper_bot fails"
            " too; empty = nobody"
        ),
    )
    helper_timeout_seconds: int = Field(
        default=90,
        gt=0,
        description="Seconds to wait for each helper bot to answer with media",
    )

    # Paths
    shared_dir: Path = Field(
        default=Path("/var/lib/fetchly/shared"),
        description=(
            "Directory for downloaded files; the worker and the Bot API server"
            " both see it"
        ),
    )
    cookies_dir: Path = Field(
        default=Path("/cookies"),
        description="Directory with cookie files, one per platform",
    )

    # Per-platform proxies (empty = direct connection)
    proxy_tiktok: SecretStr = Field(
        default=SecretStr(""),
        description="Proxy URL for TikTok; empty = direct connection",
    )
    proxy_instagram: SecretStr = Field(
        default=SecretStr(""),
        description="Proxy URL for Instagram; empty = direct connection",
    )
    proxy_youtube: SecretStr = Field(
        default=SecretStr(""),
        description="Proxy URL for YouTube; empty = direct connection",
    )
    proxy_twitter: SecretStr = Field(
        default=SecretStr(""),
        description="Proxy URL for X/Twitter; empty = direct connection",
    )
    proxy_reddit: SecretStr = Field(
        default=SecretStr(""),
        description="Proxy URL for Reddit; empty = direct connection",
    )
    proxy_facebook: SecretStr = Field(
        default=SecretStr(""),
        description="Proxy URL for Facebook; empty = direct connection",
    )

    log_level: Literal[
        "NOTSET", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"
    ] = Field(
        default="INFO",
        description="Minimum level of messages written to the log, e.g. INFO",
    )

    @field_validator("log_level", mode="before")
    @classmethod
    def _level_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value

        name = value.upper()

        return _LOG_LEVEL_ALIASES.get(name, name)

    @field_validator("allowed_chats", "trusted_user_ids", mode="before")
    @classmethod
    def _split_ids(cls, value: object) -> object:
        if isinstance(value, str):
            if value.strip() == "*":
                return None

            return frozenset(
                int(part) for part in value.split(",") if part.strip()
            )

        return value

    @model_validator(mode="after")
    def _no_removed_variables(self) -> Self:
        # In Docker compose passes every line of .env into the environment
        # The settings read a name in any case
        present = {name.upper() for name in os.environ}
        stale = [name for name in _REMOVED_VARIABLES if name in present]
        if stale:
            raise ValueError(
                "these variables are no longer read, remove them: "
                + ", ".join(stale)
            )

        return self

    @model_validator(mode="after")
    def _related_values_agree(self) -> Self:
        # A silent worker loses its job to another one after the idle time
        # the heartbeat must come first
        if self.job_heartbeat_seconds >= self.job_claim_idle_seconds:
            raise ValueError(
                "job_heartbeat_seconds must be below job_claim_idle_seconds"
            )

        if self.pause_base_seconds > self.pause_max_seconds:
            raise ValueError("pause_base_seconds is above pause_max_seconds")

        # One run of a tool alone keeps its directory that long
        if self.workdir_stale_seconds <= self.download_timeout_seconds:
            raise ValueError(
                "workdir_stale_seconds must be above download_timeout_seconds"
            )

        return self

    @property
    def trusted_users(self) -> frozenset[int]:
        return self.trusted_user_ids | {self.owner_id}

    @property
    def postgres_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    @property
    def bot_api_url(self) -> str:
        return f"http://{self.bot_api_host}:{self.bot_api_port}"

    @property
    def webhook_url(self) -> str:
        return (
            f"http://{self.gateway_host}:{self.gateway_port}"
            f"{self.webhook_path}"
        )

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def proxies(self) -> dict[Platform, SecretStr]:
        return {
            Platform.TIKTOK: self.proxy_tiktok,
            Platform.INSTAGRAM: self.proxy_instagram,
            Platform.YOUTUBE: self.proxy_youtube,
            Platform.TWITTER: self.proxy_twitter,
            Platform.REDDIT: self.proxy_reddit,
            Platform.FACEBOOK: self.proxy_facebook,
        }
