# Standard library imports
from typing import Any

# Third-party imports
import pytest

# Local imports
from fetchly.domain.enums import Platform
from fetchly.extractors.caption import build_caption, from_gallery_dl
from fetchly.extractors.config import ExtractorsSettings


def test_missing_value_from_the_settings_is_escaped_in_every_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "fetchly.extractors.caption.extractors_settings",
        ExtractorsSettings(ytdlp_missing_value="<unknown>"),
    )

    # TikTok is the only platform with the track line
    assert build_caption(Platform.TIKTOK, {}) == (
        "👤 &lt;unknown&gt;\n"
        "📅 &lt;unknown&gt;\n"
        "👁️ &lt;unknown&gt;\n"
        "🌍 &lt;unknown&gt;\n"
        "🎵 &lt;unknown&gt;"
    )


@pytest.mark.parametrize(
    ("platform", "entry", "expected"),
    [
        (
            Platform.TIKTOK,
            {
                "uploader": "some.user",
                "uploader_url": "https://www.tiktok.com/@some.user",
                "channel": "Some User",
                "upload_date": "20260102",
                "view_count": 1234567,
                "location": "UA",
                "track": "Some Song",
                "artist": "Some Artist",
            },
            '👤 <a href="https://www.tiktok.com/@some.user">some.user</a>\n'
            "📅 02.01.2026\n"
            "👁️ 1 234 567\n"
            "🌍 UA\n"
            "🎵 Some Song — Some Artist",
        ),
        (
            Platform.INSTAGRAM,
            {
                "uploader": "Some User",
                "uploader_id": "12345",
                "channel": "some.user",
                "upload_date": "20260102",
            },
            '👤 <a href="https://www.instagram.com/some.user/">Some User</a>\n'
            "📅 02.01.2026\n"
            "👁️ None\n"
            "🌍 None",
        ),
        (
            Platform.YOUTUBE,
            {
                "uploader": "Some Channel",
                "uploader_url": "https://www.youtube.com/@some",
                "channel_url": "https://www.youtube.com/channel/UC1",
                "upload_date": "20251231",
                "view_count": 1000,
                "location": "Kyiv",
                # A music video has a track, but only TikTok shows it
                "track": "Some Song",
                "artist": "Some Artist",
            },
            '👤 <a href="https://www.youtube.com/@some">Some Channel</a>\n'
            "📅 31.12.2025\n"
            "👁️ 1 000\n"
            "🌍 Kyiv",
        ),
        (
            Platform.TWITTER,
            {
                "uploader": "Some User",
                "uploader_id": "some_user",
                "uploader_url": "https://twitter.com/some_user",
                "upload_date": "20260102",
                "view_count": 999,
            },
            '👤 <a href="https://twitter.com/some_user">Some User</a>\n'
            "📅 02.01.2026\n"
            "👁️ 999\n"
            "🌍 None",
        ),
        (
            Platform.REDDIT,
            {"uploader": "some_user", "upload_date": "20260102"},
            '👤 <a href="https://www.reddit.com/user/some_user/">some_user</a>'
            "\n"
            "📅 02.01.2026\n"
            "👁️ None\n"
            "🌍 None",
        ),
        (
            Platform.FACEBOOK,
            {
                "uploader": "Some Page",
                "uploader_id": "100012345",
                "upload_date": "20260102",
                "view_count": 0,
            },
            '👤 <a href="https://www.facebook.com/100012345">Some Page</a>\n'
            "📅 02.01.2026\n"
            "👁️ 0\n"
            "🌍 None",
        ),
    ],
    ids=lambda value: value if isinstance(value, Platform) else "",
)
def test_caption_of_a_post_downloaded_by_ytdlp(
    platform: Platform, entry: dict[str, Any], expected: str
) -> None:
    assert build_caption(platform, entry) == expected


@pytest.mark.parametrize(
    ("platform", "meta", "expected"),
    [
        (
            Platform.TIKTOK,
            {
                "date": "2026-01-02 10:20:30",
                "user": "some.user",
                "author": {"uniqueId": "some.user", "nickname": "Some User"},
                "stats": {"playCount": 1234567},
                "locationCreated": "UA",
                "music": {
                    "id": "7000000000000000001",
                    "title": "Some Song (Remix)",
                    "authorName": "Some Artist",
                },
            },
            '👤 <a href="https://www.tiktok.com/@some.user">Some User</a>\n'
            "📅 02.01.2026\n"
            "👁️ 1 234 567\n"
            "🌍 UA\n"
            '🎵 <a href="https://www.tiktok.com/music/'
            'some-song-remix-7000000000000000001">'
            "Some Song (Remix) — Some Artist</a>",
        ),
        (
            Platform.INSTAGRAM,
            {
                "date": "2026-01-02 10:20:30",
                "username": "some.user",
                "fullname": "Some User",
                "location_name": "Kyiv, Ukraine",
            },
            '👤 <a href="https://www.instagram.com/some.user/">Some User</a>\n'
            "📅 02.01.2026\n"
            "👁️ None\n"
            "🌍 Kyiv, Ukraine",
        ),
        (
            Platform.TWITTER,
            {
                "date": "2026-01-02 10:20:30",
                "author": {"name": "some_user", "nick": "Some User"},
                "view_count": 54321,
            },
            '👤 <a href="https://x.com/some_user">Some User</a>\n'
            "📅 02.01.2026\n"
            "👁️ 54 321\n"
            "🌍 None",
        ),
        (
            Platform.REDDIT,
            {"date": "2026-01-02 10:20:30", "author": "some_user"},
            '👤 <a href="https://www.reddit.com/user/some_user/">some_user</a>'
            "\n"
            "📅 02.01.2026\n"
            "👁️ None\n"
            "🌍 None",
        ),
        (
            Platform.FACEBOOK,
            {
                "date": "2026-01-02 10:20:30",
                "username": "Some Page",
                "user_id": "100012345",
            },
            '👤 <a href="https://www.facebook.com/100012345">Some Page</a>\n'
            "📅 02.01.2026\n"
            "👁️ None\n"
            "🌍 None",
        ),
    ],
    ids=lambda value: value if isinstance(value, Platform) else "",
)
def test_caption_of_a_post_downloaded_by_gallery_dl(
    platform: Platform, meta: dict[str, Any], expected: str
) -> None:
    assert build_caption(platform, from_gallery_dl(platform, meta)) == expected


@pytest.mark.parametrize(
    ("platform", "meta", "author"),
    [
        (
            Platform.TIKTOK,
            {"user": "some.user"},
            '👤 <a href="https://www.tiktok.com/@some.user">some.user</a>',
        ),
        (
            Platform.INSTAGRAM,
            {"username": "some.user", "fullname": ""},
            '👤 <a href="https://www.instagram.com/some.user/">some.user</a>',
        ),
        (
            Platform.TWITTER,
            {"author": {"name": "some_user"}},
            '👤 <a href="https://x.com/some_user">some_user</a>',
        ),
    ],
    ids=lambda value: value if isinstance(value, Platform) else "",
)
def test_handle_stands_in_for_a_missing_display_name(
    platform: Platform, meta: dict[str, Any], author: str
) -> None:
    caption = build_caption(platform, from_gallery_dl(platform, meta))

    assert caption.splitlines()[0] == author


@pytest.mark.parametrize("platform", list(Platform))
def test_empty_gallery_dl_metadata_gives_only_placeholders(
    platform: Platform,
) -> None:
    lines = build_caption(platform, from_gallery_dl(platform, {})).split("\n")

    assert lines[:4] == ["👤 None", "📅 None", "👁️ None", "🌍 None"]


def test_zero_views_are_unknown_on_twitter_and_real_on_tiktok() -> None:
    twitter = from_gallery_dl(Platform.TWITTER, {"view_count": 0})
    tiktok = from_gallery_dl(Platform.TIKTOK, {"stats": {"playCount": 0}})

    # The third line is the views
    assert build_caption(Platform.TWITTER, twitter).split("\n")[2] == "👁️ None"
    assert build_caption(Platform.TIKTOK, tiktok).split("\n")[2] == "👁️ 0"


def test_author_without_a_profile_is_plain_text() -> None:
    caption = build_caption(Platform.YOUTUBE, {"uploader": "Some Channel"})

    assert caption.split("\n")[0] == "👤 Some Channel"


def test_html_from_the_post_is_escaped() -> None:
    entry = {
        "uploader": "<b>Tom & Co</b>",
        "uploader_url": 'https://example.com/?a=1&b="2"',
        "location": "<Kyiv>",
        "track": "<i>Song</i>",
        "artist": "A & B",
        "track_url": "https://example.com/?c=3&d=4",
    }

    assert build_caption(Platform.TIKTOK, entry) == (
        '👤 <a href="https://example.com/?a=1&amp;b=&quot;2&quot;">'
        "&lt;b&gt;Tom &amp; Co&lt;/b&gt;</a>\n"
        "📅 None\n"
        "👁️ None\n"
        "🌍 &lt;Kyiv&gt;\n"
        '🎵 <a href="https://example.com/?c=3&amp;d=4">'
        "&lt;i&gt;Song&lt;/i&gt; — A &amp; B</a>"
    )


@pytest.mark.parametrize(
    ("music", "expected"),
    [
        (
            # No Latin letter or digit is left for the address
            {"id": "71", "title": "Пісня", "authorName": "Гурт"},
            '🎵 <a href="https://www.tiktok.com/music/sound-71">'
            "Пісня — Гурт</a>",
        ),
        ({"title": "Some Song"}, "🎵 Some Song"),
        ({"id": "71", "authorName": "Some Artist"}, "🎵 None"),
    ],
    ids=["title not in Latin", "no id and artist", "no title"],
)
def test_tiktok_track_line_with_incomplete_music(
    music: dict[str, str], expected: str
) -> None:
    entry = from_gallery_dl(Platform.TIKTOK, {"music": music})

    assert build_caption(Platform.TIKTOK, entry).split("\n")[4] == expected
