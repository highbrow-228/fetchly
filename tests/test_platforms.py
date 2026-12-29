# Standard library imports
import asyncio
from collections import Counter
from pathlib import Path
from typing import Optional, Union

# Third-party imports
import pytest

# Local imports
from fetchly.domain.enums import Platform
from fetchly.extractors.errors import ExtractionTimeoutError
from fetchly.extractors.gallerydl import GalleryDlExtractor
from fetchly.extractors.models import ExtractorOptions, ProcessOutput
from fetchly.extractors.workspace import Workspace
from fetchly.extractors.ytdlp import YtDlpExtractor
from fetchly.platforms.base import PlatformProfile
from fetchly.platforms.registry import PROFILES, profile_for_host


class Site(PlatformProfile):
    """A platform that relies on the base class alone."""

    platform = Platform.REDDIT
    hosts = frozenset({"site.example", "s.example"})
    short_hosts = frozenset({"s.example"})
    post_path = r"/post/\d+"
    ytdlp_extractors = ("site",)


def _extractor(
    extractor_class: type[Union[YtDlpExtractor, GalleryDlExtractor]],
    folder: Path,
) -> Union[YtDlpExtractor, GalleryDlExtractor]:
    options = ExtractorOptions(
        timeout_seconds=30,
        max_bytes=50_000_000,
        max_duration_seconds=900,
        max_height=1080,
        max_items=10,
        proxies={},
    )

    return extractor_class(
        options, Workspace(folder / "work", folder / "cookies")
    )


def _command(
    monkeypatch: pytest.MonkeyPatch,
    extractor: Union[YtDlpExtractor, GalleryDlExtractor],
) -> list[str]:
    """The command an extractor runs for a post."""
    commands: list[list[str]] = []

    async def record(
        command: list[str],
        timeout_seconds: float,
        *,
        tool: Optional[str] = None,
    ) -> ProcessOutput:
        commands.append(command)
        raise ExtractionTimeoutError(tool or command[0])

    monkeypatch.setattr("fetchly.extractors.tool.run_process", record)
    with pytest.raises(ExtractionTimeoutError):
        asyncio.run(
            extractor.extract("https://www.tiktok.com/@user/video/7412345678")
        )

    return commands[0]


def test_every_platform_has_its_own_profile() -> None:
    assert {key: profile.platform for key, profile in PROFILES.items()} == {
        platform: platform for platform in Platform
    }


def test_no_host_belongs_to_two_platforms() -> None:
    owners = Counter(
        host for profile in PROFILES.values() for host in profile.hosts
    )

    assert [host for host, count in owners.items() if count > 1] == []


@pytest.mark.parametrize("platform", list(Platform))
def test_short_hosts_are_among_the_hosts_of_the_platform(
    platform: Platform,
) -> None:
    profile = PROFILES[platform]

    assert profile.short_hosts - profile.hosts == set()


@pytest.mark.parametrize("platform", list(Platform))
def test_hosts_are_lower_case_and_without_www(platform: Platform) -> None:
    wrong = [
        host
        for host in PROFILES[platform].hosts
        if host != host.lower() or host.startswith("www.")
    ]

    assert wrong == []


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("tiktok.com", Platform.TIKTOK),
        ("TikTok.com", Platform.TIKTOK),
        ("www.tiktok.com", Platform.TIKTOK),
        ("tiktok.com.", Platform.TIKTOK),
        ("WWW.TikTok.com.", Platform.TIKTOK),
        ("youtu.be", Platform.YOUTUBE),
    ],
)
def test_host_is_found_in_any_spelling(host: str, expected: Platform) -> None:
    profile = profile_for_host(host)

    assert profile is not None
    assert profile.platform == expected


@pytest.mark.parametrize(
    "host", ["", "example.com", "cdn.tiktok.com", "evil-tiktok.com"]
)
def test_host_that_is_not_listed_has_no_profile(host: str) -> None:
    assert profile_for_host(host) is None


def test_ytdlp_may_use_only_the_extractors_of_the_platforms(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    command = _command(monkeypatch, _extractor(YtDlpExtractor, tmp_path))

    # No "generic", it would follow a post to any site
    assert command[command.index("--use-extractors") + 1] == (
        r"tiktok.*,vm\.tiktok,instagram.*,youtube.*,twitter.*,reddit,"
        r"facebook.*"
    )


def test_gallery_dl_may_use_only_the_modules_of_the_platforms(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    command = _command(monkeypatch, _extractor(GalleryDlExtractor, tmp_path))

    assert [part for part in command if "extractor.modules" in part] == [
        "extractor.modules=tiktok,instagram,twitter,reddit,facebook"
    ]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://tiktok.com/@user/video/7412345678", True),
        ("https://instagram.com/p/DAbc_1-xYz", True),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", False),
        ("https://x.com/user/status/1812345678", True),
        ("https://reddit.com/r/sub/comments/1abc2de", True),
        ("https://facebook.com/reel/1234567890", True),
    ],
)
def test_gallery_dl_supports_every_platform_but_youtube(
    tmp_path: Path, url: str, expected: bool
) -> None:
    assert _extractor(GalleryDlExtractor, tmp_path).supports(url) is expected


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/stories/some.user/3141592653", {Platform.INSTAGRAM}),
        ("/p/DAbc_1-xYz", set()),
        # A user may be called like that
        ("/stories", set()),
        ("/some.user/stories/3141592653", set()),
    ],
)
def test_only_an_instagram_stories_path_names_a_story(
    path: str, expected: set[Platform]
) -> None:
    named = {
        platform
        for platform, profile in PROFILES.items()
        if profile.names_story(path)
    }

    assert named == expected


def test_only_tiktok_captions_have_a_track() -> None:
    with_track = [
        platform
        for platform, profile in PROFILES.items()
        if profile.caption_has_track
    ]

    assert with_track == [Platform.TIKTOK]


@pytest.mark.parametrize(
    ("host", "path", "expected"),
    [
        ("s.example", "/ZMabc123", "https://s.example/ZMabc123"),
        ("s.example", "/abc.jpg", "https://s.example/abc.jpg"),
        ("s.example", "/ZMabc123/", "https://s.example/ZMabc123"),
        ("www.s.example", "/ZMabc123", "https://s.example/ZMabc123"),
        # A short host does not follow `post_path`
        ("s.example", "/post/12", None),
        ("s.example", "/", None),
        ("site.example", "/post/12", "https://site.example/post/12"),
        ("site.example", "/post/12/", "https://site.example/post/12"),
        ("www.site.example", "/post/12", "https://site.example/post/12"),
        ("site.example", "/ZMabc123", None),
        ("site.example", "/post/12/likes", None),
    ],
)
def test_base_profile_accepts_only_posts_and_cleans_their_links(
    host: str, path: str, expected: Optional[str]
) -> None:
    assert Site().canonical_url(host, path, "utm_source=a") == expected
