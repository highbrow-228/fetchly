# Third-party imports
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ExtractorsSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="EXTRACTORS_")

    # Files
    video_extensions: frozenset[str] = Field(
        default=frozenset({".mp4", ".mov", ".m4v", ".webm", ".mkv"}),
        description="File suffixes sent as video, lower case with the dot",
    )
    photo_extensions: frozenset[str] = Field(
        default=frozenset({".jpg", ".jpeg", ".png", ".webp"}),
        description="File suffixes sent as photo, lower case with the dot",
    )
    audio_extensions: frozenset[str] = Field(
        default=frozenset({".mp3", ".m4a", ".aac", ".ogg", ".opus", ".wav"}),
        description=(
            "File suffixes taken as the sound track of a photo post, lower"
            " case with the dot"
        ),
    )

    # Tool errors
    block_markers: tuple[str, ...] = Field(
        default=(
            "http error 429",
            "429 too many requests",
            "too many requests",
            "rate limit",
            "rate-limit",
            "not a bot",
            "challengeerror",
        ),
        description=(
            "Lower-case signs in a tool's error lines that the platform is"
            " throttling; worth a pause"
        ),
    )
    login_markers: tuple[str, ...] = Field(
        default=(
            "login required",
            "login_required",
            "sign in to confirm",
            "requires authentication",
            "redirect to login page",
            "authenticationerror",
            "authorizationerror",
            "authrequired",
        ),
        description=(
            "Lower-case signs that this one post needs an account (private,"
            " age-gated); no reason to pause"
        ),
    )
    transient_markers: tuple[str, ...] = Field(
        default=(
            "timed out",
            "timeout",
            "connection",
            "temporary failure",
            "http error 5",
        ),
        description=(
            "Lower-case signs of a network hiccup; the same link may well"
            " work on the next attempt"
        ),
    )
    retry_later_markers: tuple[str, ...] = Field(
        default=(
            "ip address is blocked",
            "post not available",
        ),
        description=(
            "Lower-case signs worth another try whatever the exit status."
            " TikTok says these about deleted posts and about fresh ones"
            " alike, a fresh post opens a minute later, and gallery-dl even"
            " exits with 0 after them"
        ),
    )
    error_boilerplate: str = Field(
        default="; please report this issue",
        description=(
            "Request to report the error that yt-dlp ends unexpected errors"
            " with; cut off as noise for the reader"
        ),
    )
    error_detail_limit: int = Field(
        default=300,
        ge=1,
        description="Longest error text kept for the log, in characters",
    )

    # yt-dlp
    ytdlp_extractors: str = Field(
        default=(
            r"tiktok.*,vm\.tiktok,instagram.*,youtube.*,twitter.*,reddit,"
            r"facebook.*"
        ),
        description=(
            'yt-dlp extractors that are loaded, without "generic", so a post'
            " cannot hand the tool off to another site"
        ),
    )
    ytdlp_meta_file: str = Field(
        default="meta.jsonl",
        min_length=1,
        description="File in the workdir yt-dlp prints the metadata to",
    )
    ytdlp_meta_template: str = Field(
        default=(
            "after_move:%(.{id,playlist_id,duration,width,height,vcodec,"
            "filepath,uploader,uploader_id,uploader_url,channel,channel_url,"
            "upload_date,view_count,location,track,artist})j"
        ),
        description="yt-dlp output template of one line of the metadata file",
    )
    ytdlp_missing_value: str = Field(
        default="None",
        description="What a caption shows for a value the post does not have",
    )

    # gallery-dl
    gallery_dl_exit_auth: int = Field(
        default=16,
        ge=1,
        description=(
            "Bit of the gallery-dl exit status that means an authentication"
            " or authorization error"
        ),
    )
    gallery_dl_modules: str = Field(
        default="tiktok,instagram,twitter,reddit,facebook",
        description=(
            "gallery-dl extractor modules that are loaded, so a post cannot"
            " hand the tool off to another site"
        ),
    )

    # Slideshow
    slide_seconds: int = Field(
        default=3, gt=0, description="Seconds each photo stays on screen"
    )
    slideshow_fps: int = Field(
        default=25,
        gt=0,
        description="Frames per second of the slideshow video",
    )
    slideshow_max_side: int = Field(
        default=1280,
        ge=2,
        description=(
            "Longest side of the slideshow video in pixels; stills gain"
            " nothing from more"
        ),
    )
    slideshow_file_name: str = Field(
        default="slideshow.mp4",
        min_length=1,
        description="File name of the finished slideshow in the workdir",
    )
    slideshow_round_file_name: str = Field(
        default="round.mp4",
        min_length=1,
        description=(
            "File name of one silent round of the photos, deleted once the"
            " slideshow is built"
        ),
    )

    # Workspace
    workdir_prefix: str = Field(
        default="job-",
        min_length=1,
        description="Start of the name of the temporary directory of a job",
    )


extractors_settings = ExtractorsSettings()
