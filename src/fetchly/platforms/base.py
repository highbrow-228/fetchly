# Standard library imports
import re
from typing import Any, ClassVar, Optional
from urllib.parse import urlunsplit

# Local imports
from fetchly.domain.enums import Platform


class PlatformProfile:
    """Everything the service knows about one platform: which links are its
    posts, which tool modules download them and how its metadata reads.

    A new platform is a subclass in its own module and a line in
    `registry.py`. The base class handles a link by its path alone and adds
    nothing to a caption.
    """

    platform: ClassVar[Platform]
    # Exact and without "www."
    # other subdomains are redirectors, CDNs or unrelated services
    hosts: ClassVar[frozenset[str]]
    # The whole path of a short link is one opaque code
    # or a file name, as on i.redd.it
    short_hosts: ClassVar[frozenset[str]] = frozenset()
    # Regular expression of the path of a single post
    # profiles, feeds, searches and redirectors are not media links
    post_path: ClassVar[str]
    # Only these are loaded, so a post cannot hand the tool off to
    # another site
    ytdlp_extractors: ClassVar[tuple[str, ...]]
    # None means gallery-dl is not used for the platform
    gallery_dl_module: ClassVar[Optional[str]] = None
    caption_has_track: ClassVar[bool] = False

    def canonical_url(self, host: str, path: str, query: str) -> Optional[str]:
        """The link of a post in the one form the cache and the locks know
        it by, or None if the link is not a post.

        `host` is lower case and without the trailing dot.
        """
        path = path.rstrip("/")
        host = host.removeprefix("www.")

        pattern = (
            r"/[\w-]+(\.\w+)?" if host in self.short_hosts else self.post_path
        )
        if not re.fullmatch(pattern, path):
            return None

        return urlunsplit(("https", host, path, "", ""))

    def names_story(self, path: str) -> bool:
        """Whether the path of a link says the post is a story."""
        return False

    def gallery_dl_fields(self, meta: dict[str, Any]) -> dict[str, Any]:
        """gallery-dl post metadata under the yt-dlp field names a caption
        is built from.
        """
        return {}

    def profile_url(self, entry: dict[str, Any]) -> Optional[str]:
        """Link to the author, built from the handle or id, for the tools
        that return none.
        """
        return None


def as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}
