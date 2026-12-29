# Standard library imports
import re
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

# Local imports
from fetchly.domain.enums import Platform
from fetchly.links.config import links_settings
from fetchly.links.models import Link
from fetchly.links.platform import platform_for_host


def parse_link(raw: str) -> Optional[Link]:
    """Return the normalized link, or None if the URL is not supported."""
    candidate = raw.strip()
    if "://" not in candidate:
        candidate = "https://" + candidate

    try:
        parts = urlsplit(candidate)
    except ValueError:
        # An unclosed IPv6 bracket and the like
        return None

    host = (parts.hostname or "").lower()
    platform = platform_for_host(host)
    if platform is None or parts.scheme not in ("http", "https"):
        return None

    if platform is Platform.YOUTUBE:
        url = _youtube(host, parts.path, parts.query)
    else:
        url = _generic(platform, host, parts.path, parts.query)

    return Link(platform=platform, url=url) if url else None


def _generic(
    platform: Platform, host: str, path: str, query: str
) -> Optional[str]:
    path = path.rstrip("/")
    host = host.removeprefix("www.")

    if (
        platform is Platform.FACEBOOK
        and path in links_settings.facebook_query_paths
    ):
        post_params = _keep_params(query, links_settings.facebook_params)
        if post_params:
            return urlunsplit(("https", host, path, post_params, ""))

    pattern = (
        links_settings.short_path
        if host in links_settings.short_hosts
        else links_settings.post_paths[platform]
    )
    if not re.fullmatch(pattern, path):
        return None

    return urlunsplit(("https", host, path, "", ""))


def _youtube(host: str, path: str, query: str) -> Optional[str]:
    video_id: Optional[str] = None

    if host.endswith("youtu.be"):
        video_id = path.strip("/").split("/")[0]
    elif path == "/watch":
        video_id = parse_qs(query).get("v", [""])[0]
    else:
        for prefix in links_settings.youtube_path_prefixes:
            if path.startswith(prefix):
                video_id = path.removeprefix(prefix).split("/")[0]

    # A decoded query value may carry "&" and smuggle other parameters in
    if not video_id or not re.fullmatch(r"[A-Za-z0-9_-]+", video_id):
        return None

    return f"https://www.youtube.com/watch?v={video_id}"


def _keep_params(query: str, names: tuple[str, ...]) -> str:
    params = parse_qs(query)
    return urlencode(
        [(name, params[name][0]) for name in names if name in params]
    )
