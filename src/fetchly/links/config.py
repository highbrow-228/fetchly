# Third-party imports
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Local imports
from fetchly.domain.enums import Platform


class LinksSettings(BaseSettings):
    # No env_file: the values come from the environment, which compose
    # fills from .env
    # Reading the file here would happen on import, in every test
    model_config = SettingsConfigDict(env_prefix="LINKS_")

    hosts: dict[str, Platform] = Field(
        default={
            "tiktok.com": Platform.TIKTOK,
            "m.tiktok.com": Platform.TIKTOK,
            "vm.tiktok.com": Platform.TIKTOK,
            "vt.tiktok.com": Platform.TIKTOK,
            "instagram.com": Platform.INSTAGRAM,
            "instagr.am": Platform.INSTAGRAM,
            "youtube.com": Platform.YOUTUBE,
            "m.youtube.com": Platform.YOUTUBE,
            "music.youtube.com": Platform.YOUTUBE,
            "youtu.be": Platform.YOUTUBE,
            "twitter.com": Platform.TWITTER,
            "mobile.twitter.com": Platform.TWITTER,
            "x.com": Platform.TWITTER,
            "mobile.x.com": Platform.TWITTER,
            "reddit.com": Platform.REDDIT,
            "old.reddit.com": Platform.REDDIT,
            "new.reddit.com": Platform.REDDIT,
            "redd.it": Platform.REDDIT,
            "v.redd.it": Platform.REDDIT,
            "i.redd.it": Platform.REDDIT,
            "facebook.com": Platform.FACEBOOK,
            "m.facebook.com": Platform.FACEBOOK,
            "web.facebook.com": Platform.FACEBOOK,
            "fb.watch": Platform.FACEBOOK,
        },
        description=(
            'Hosts of every platform, exact and without "www."; other'
            " subdomains are redirectors, CDNs or unrelated services"
        ),
    )
    facebook_params: tuple[str, ...] = Field(
        default=("v", "story_fbid", "fbid", "id"),
        description=(
            "Query parameters of a Facebook link that identify the media;"
            " everything else is tracking noise"
        ),
    )
    youtube_path_prefixes: tuple[str, ...] = Field(
        default=("/shorts/", "/live/", "/embed/"),
        description=(
            "Starts of the YouTube paths that carry the video id in the"
            " path"
        ),
    )
    post_paths: dict[Platform, str] = Field(
        default={
            Platform.TIKTOK: r"/@[^/]+/(video|photo)/\d+|/t/\w+",
            Platform.INSTAGRAM: (
                r"/([^/]+/)?(p|reel|reels|tv)/[\w-]+|/share/((p|reel)/)?[\w-]+|/stories/[^/]+/\d+"
            ),
            Platform.TWITTER: (
                r"/(i/web|[^/]+)/status(es)?/\d+(/(photo|video)/\d+)?"
            ),
            Platform.REDDIT: (
                r"(/(r|u|user)/[^/]+)?/comments/\w+(/[^/]*(/\w+)?)?|/r/[^/]+/s/\w+|/gallery/\w+"
            ),
            Platform.FACEBOOK: (
                r"/reel/\d+|/share(/[vrp])?/\w+|/videos/\d+|/[^/]+/(videos|posts)/([^/]+/)?\w+"
                r"|/groups/[^/]+/(permalink|posts)/\d+|/[^/]+/photos/[^/]+/\d+"
            ),
        },
        description=(
            "Regular expression of the path of a single post, per platform;"
            " profiles, feeds, searches and redirectors are not media links"
        ),
    )
    facebook_query_paths: tuple[str, ...] = Field(
        default=(
            "/watch",
            "/photo",
            "/photo.php",
            "/video.php",
            "/story.php",
            "/permalink.php",
        ),
        description=("Facebook pages whose post is named by the query string"),
    )
    short_hosts: tuple[str, ...] = Field(
        default=(
            "vm.tiktok.com",
            "vt.tiktok.com",
            "redd.it",
            "v.redd.it",
            "i.redd.it",
            "fb.watch",
        ),
        description=(
            "Short-link hosts; the whole path is one opaque code (or a file"
            " name on i.redd.it)"
        ),
    )
    short_path: str = Field(
        default=r"/[\w-]+(\.\w+)?",
        description=("Regular expression of the path of a short link"),
    )


links_settings = LinksSettings()
