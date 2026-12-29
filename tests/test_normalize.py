# Standard library imports
from datetime import UTC, datetime
from typing import Optional

# Third-party imports
import pytest
from aiogram.types import Chat, Message, MessageEntity

# Local imports
from fetchly.domain.enums import Platform
from fetchly.gateway.entities import message_links
from fetchly.links import parse_link
from fetchly.links.platform import detect_platform


def _url(raw: str) -> Optional[str]:
    link = parse_link(raw)

    return link.url if link else None


@pytest.mark.parametrize("raw", ["https://[abc", "[abc"])
def test_malformed_url_is_not_a_link(raw: str) -> None:
    assert parse_link(raw) is None


def test_malformed_url_does_not_hide_the_other_link_of_the_message() -> None:
    message = Message(
        message_id=7,
        date=datetime(2026, 1, 2, tzinfo=UTC),
        chat=Chat(id=-1001, type="supergroup"),
        text="one two",
        entities=[
            MessageEntity(
                type="text_link", offset=0, length=3, url="https://[abc"
            ),
            MessageEntity(
                type="text_link",
                offset=4,
                length=3,
                url="https://youtu.be/dQw4w9WgXcQ",
            ),
        ],
    )

    links = message_links(message, limit=5)

    assert [link.url for link in links] == [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    ]


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL1",
        "https://youtu.be/dQw4w9WgXcQ?si=abc",
        "https://youtube.com/shorts/dQw4w9WgXcQ",
        "https://youtube.com/live/dQw4w9WgXcQ",
        "https://youtube.com/embed/dQw4w9WgXcQ",
    ],
)
def test_youtube_link_of_any_form_becomes_the_watch_page(raw: str) -> None:
    assert _url(raw) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://youtu.be/a", "https://www.youtube.com/watch?v=a"),
        (
            "https://youtu.be/a_B-9defghijklmnopqrst",
            "https://www.youtube.com/watch?v=a_B-9defghijklmnopqrst",
        ),
    ],
    ids=["one character", "long, with underscore and hyphen"],
)
def test_youtube_id_may_have_any_length(raw: str, expected: str) -> None:
    assert _url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        # Decodes to "a&list=PL1"
        "https://youtube.com/watch?v=a%26list%3DPL1",
        # Decodes to a good id and a line break
        "https://youtube.com/watch?v=dQw4w9WgXcQ%0A",
        # The last letter is not a Latin one
        "https://youtube.com/watch?v=dQw4w9WgXcї",
        "https://youtu.be/a%26list%3DPL1",
        "https://youtube.com/shorts/a%26list%3DPL1",
        "https://youtube.com/live/a%26list%3DPL1",
        "https://youtube.com/embed/a%26list%3DPL1",
    ],
)
def test_youtube_id_with_a_foreign_character_is_not_a_link(raw: str) -> None:
    assert parse_link(raw) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://www.tiktok.com/@some.user/video/7412345678901234567?is_from_webapp=1&sender_device=pc",
            "https://tiktok.com/@some.user/video/7412345678901234567",
        ),
        (
            "https://www.tiktok.com/@some.user/photo/7412345678901234567",
            "https://tiktok.com/@some.user/photo/7412345678901234567",
        ),
        (
            "https://www.tiktok.com/t/ZT8abcDEF/",
            "https://tiktok.com/t/ZT8abcDEF",
        ),
        (
            "https://vm.tiktok.com/ZMabc123/",
            "https://vm.tiktok.com/ZMabc123",
        ),
        (
            "https://vt.tiktok.com/ZSabc-12_/",
            "https://vt.tiktok.com/ZSabc-12_",
        ),
        (
            "https://m.tiktok.com/@some.user/video/7412345678901234567",
            "https://m.tiktok.com/@some.user/video/7412345678901234567",
        ),
    ],
)
def test_tiktok_post_link_gets_its_canonical_form(
    raw: str, expected: str
) -> None:
    link = parse_link(raw)

    assert link is not None
    assert (link.platform, link.url) == ("tiktok", expected)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://www.instagram.com/p/DAbc_1-xYz/?igsh=MWQ1ZGUx",
            "https://instagram.com/p/DAbc_1-xYz",
        ),
        (
            "https://www.instagram.com/reel/DAbc_1-xYz/?utm_source=ig_web_copy_link",
            "https://instagram.com/reel/DAbc_1-xYz",
        ),
        (
            "https://www.instagram.com/reels/DAbc_1-xYz/",
            "https://instagram.com/reels/DAbc_1-xYz",
        ),
        (
            "https://www.instagram.com/tv/DAbc_1-xYz/",
            "https://instagram.com/tv/DAbc_1-xYz",
        ),
        (
            "https://www.instagram.com/some.user/p/DAbc_1-xYz/",
            "https://instagram.com/some.user/p/DAbc_1-xYz",
        ),
        (
            "https://www.instagram.com/some.user/reel/DAbc_1-xYz/",
            "https://instagram.com/some.user/reel/DAbc_1-xYz",
        ),
        (
            "https://www.instagram.com/share/BAabc_1-x",
            "https://instagram.com/share/BAabc_1-x",
        ),
        (
            "https://www.instagram.com/share/p/BAabc_1-x",
            "https://instagram.com/share/p/BAabc_1-x",
        ),
        (
            "https://www.instagram.com/share/reel/BAabc_1-x/",
            "https://instagram.com/share/reel/BAabc_1-x",
        ),
        (
            "https://www.instagram.com/stories/some.user/3141592653589793238/",
            "https://instagram.com/stories/some.user/3141592653589793238",
        ),
        (
            "https://instagr.am/p/DAbc_1-xYz/",
            "https://instagr.am/p/DAbc_1-xYz",
        ),
    ],
)
def test_instagram_post_link_gets_its_canonical_form(
    raw: str, expected: str
) -> None:
    link = parse_link(raw)

    assert link is not None
    assert (link.platform, link.url) == ("instagram", expected)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://twitter.com/some_user/status/1812345678901234567",
            "https://twitter.com/some_user/status/1812345678901234567",
        ),
        (
            "https://x.com/some_user/status/1812345678901234567?s=20&t=abc",
            "https://x.com/some_user/status/1812345678901234567",
        ),
        (
            "https://mobile.twitter.com/some_user/status/1812345678901234567",
            "https://mobile.twitter.com/some_user/status/1812345678901234567",
        ),
        (
            "https://mobile.x.com/some_user/status/1812345678901234567",
            "https://mobile.x.com/some_user/status/1812345678901234567",
        ),
        (
            "https://twitter.com/some_user/statuses/1812345678901234567",
            "https://twitter.com/some_user/statuses/1812345678901234567",
        ),
        (
            "https://x.com/i/web/status/1812345678901234567",
            "https://x.com/i/web/status/1812345678901234567",
        ),
        (
            "https://x.com/some_user/status/1812345678901234567/photo/1",
            "https://x.com/some_user/status/1812345678901234567/photo/1",
        ),
        (
            "https://x.com/some_user/status/1812345678901234567/video/1",
            "https://x.com/some_user/status/1812345678901234567/video/1",
        ),
    ],
)
def test_twitter_post_link_gets_its_canonical_form(
    raw: str, expected: str
) -> None:
    link = parse_link(raw)

    assert link is not None
    assert (link.platform, link.url) == ("twitter", expected)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://www.reddit.com/r/some_sub/comments/1abc2de/some_title/?utm_source=share",
            "https://reddit.com/r/some_sub/comments/1abc2de/some_title",
        ),
        (
            "https://www.reddit.com/r/some_sub/comments/1abc2de/some_title/k9xyz/",
            "https://reddit.com/r/some_sub/comments/1abc2de/some_title/k9xyz",
        ),
        (
            "https://www.reddit.com/user/some_user/comments/1abc2de/some_title/",
            "https://reddit.com/user/some_user/comments/1abc2de/some_title",
        ),
        (
            "https://www.reddit.com/comments/1abc2de",
            "https://reddit.com/comments/1abc2de",
        ),
        (
            "https://www.reddit.com/r/some_sub/s/AbCd123",
            "https://reddit.com/r/some_sub/s/AbCd123",
        ),
        (
            "https://www.reddit.com/gallery/1abc2de",
            "https://reddit.com/gallery/1abc2de",
        ),
        (
            "https://old.reddit.com/r/some_sub/comments/1abc2de/",
            "https://old.reddit.com/r/some_sub/comments/1abc2de",
        ),
        (
            "https://new.reddit.com/r/some_sub/comments/1abc2de/",
            "https://new.reddit.com/r/some_sub/comments/1abc2de",
        ),
        (
            "https://redd.it/1abc2de",
            "https://redd.it/1abc2de",
        ),
        (
            "https://v.redd.it/a1b2c3d4e5f6",
            "https://v.redd.it/a1b2c3d4e5f6",
        ),
        (
            "https://i.redd.it/a1b2c3d4e5f6.jpeg",
            "https://i.redd.it/a1b2c3d4e5f6.jpeg",
        ),
    ],
)
def test_reddit_post_link_gets_its_canonical_form(
    raw: str, expected: str
) -> None:
    link = parse_link(raw)

    assert link is not None
    assert (link.platform, link.url) == ("reddit", expected)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://www.facebook.com/reel/1234567890123456/?mibextid=abc",
            "https://facebook.com/reel/1234567890123456",
        ),
        (
            "https://www.facebook.com/share/v/1AbCdEfGhI/",
            "https://facebook.com/share/v/1AbCdEfGhI",
        ),
        (
            "https://www.facebook.com/share/r/1AbCdEfGhI/",
            "https://facebook.com/share/r/1AbCdEfGhI",
        ),
        (
            "https://www.facebook.com/share/p/1AbCdEfGhI/",
            "https://facebook.com/share/p/1AbCdEfGhI",
        ),
        (
            "https://www.facebook.com/share/1AbCdEfGhI/",
            "https://facebook.com/share/1AbCdEfGhI",
        ),
        (
            "https://www.facebook.com/videos/1234567890123456",
            "https://facebook.com/videos/1234567890123456",
        ),
        (
            "https://www.facebook.com/some.page/videos/1234567890123456/",
            "https://facebook.com/some.page/videos/1234567890123456",
        ),
        (
            "https://www.facebook.com/some.page/posts/pfbid02abcDEF",
            "https://facebook.com/some.page/posts/pfbid02abcDEF",
        ),
        (
            "https://www.facebook.com/groups/12345/permalink/67890/",
            "https://facebook.com/groups/12345/permalink/67890",
        ),
        (
            "https://www.facebook.com/some.page/photos/a.123/456/",
            "https://facebook.com/some.page/photos/a.123/456",
        ),
        (
            "https://www.facebook.com/watch/?ref=sharing&v=1234567890123456",
            "https://facebook.com/watch?v=1234567890123456",
        ),
        (
            "https://m.facebook.com/story.php?id=1000123&story_fbid=pfbid02abc&_rdr",
            "https://m.facebook.com/story.php?story_fbid=pfbid02abc&id=1000123",
        ),
        (
            "https://web.facebook.com/reel/1234567890123456",
            "https://web.facebook.com/reel/1234567890123456",
        ),
        (
            "https://fb.watch/aBcD_12-xY/",
            "https://fb.watch/aBcD_12-xY",
        ),
    ],
)
def test_facebook_post_link_gets_its_canonical_form(
    raw: str, expected: str
) -> None:
    link = parse_link(raw)

    assert link is not None
    assert (link.platform, link.url) == ("facebook", expected)


@pytest.mark.parametrize(
    "raw",
    [
        "https://x.com/some_user/status/1812345678901234567",
        "http://x.com/some_user/status/1812345678901234567",
        "x.com/some_user/status/1812345678901234567",
        "www.x.com/some_user/status/1812345678901234567",
        "HTTPS://WWW.X.COM/some_user/status/1812345678901234567",
        "  https://x.com/some_user/status/1812345678901234567\n",
        "https://x.com/some_user/status/1812345678901234567/",
        "https://x.com/some_user/status/1812345678901234567?utm_source=a",
        "https://x.com/some_user/status/1812345678901234567#reply",
    ],
)
def test_spelling_of_a_link_does_not_change_its_canonical_form(
    raw: str,
) -> None:
    assert _url(raw) == "https://x.com/some_user/status/1812345678901234567"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "https://tiktok.com./@some.user/video/7412345678901234567",
            "https://tiktok.com/@some.user/video/7412345678901234567",
        ),
        (
            "https://WWW.TikTok.com./@some.user/video/7412345678901234567",
            "https://tiktok.com/@some.user/video/7412345678901234567",
        ),
        ("https://vm.tiktok.com./ZMabc123", "https://vm.tiktok.com/ZMabc123"),
        (
            "https://www.instagram.com./p/DAbc_1-xYz/",
            "https://instagram.com/p/DAbc_1-xYz",
        ),
        (
            "https://x.com./some_user/status/1812345678901234567",
            "https://x.com/some_user/status/1812345678901234567",
        ),
        (
            "https://www.reddit.com./r/some_sub/comments/1abc2de/",
            "https://reddit.com/r/some_sub/comments/1abc2de",
        ),
        ("https://redd.it./1abc2de", "https://redd.it/1abc2de"),
        (
            "https://www.facebook.com./watch/?v=1234567890123456",
            "https://facebook.com/watch?v=1234567890123456",
        ),
        ("https://fb.watch./aBcD_12-xY/", "https://fb.watch/aBcD_12-xY"),
        (
            "https://www.youtube.com./watch?v=dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        ),
        (
            "https://youtu.be./dQw4w9WgXcQ",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        ),
    ],
)
def test_dot_after_the_host_does_not_change_the_canonical_form(
    raw: str, expected: str
) -> None:
    assert _url(raw) == expected


def test_facebook_page_keeps_only_the_post_parameters_in_fixed_order() -> None:
    raw = (
        "https://www.facebook.com/photo.php"
        "?id=4&set=a.5&fbid=3&story_fbid=2&utm_source=b&v=1"
    )

    assert _url(raw) == (
        "https://facebook.com/photo.php?v=1&story_fbid=2&fbid=3&id=4"
    )


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "hello",
        # Profiles
        "https://www.tiktok.com/@some.user",
        "https://www.instagram.com/some.user/",
        "https://www.youtube.com/@some.user",
        "https://x.com/some_user",
        "https://www.reddit.com/user/some_user/",
        "https://www.facebook.com/some.page",
        # Feeds and searches
        "https://www.tiktok.com/foryou",
        "https://www.tiktok.com/search?q=cats",
        "https://www.instagram.com/explore/tags/cats/",
        "https://www.youtube.com/results?search_query=cats",
        "https://x.com/home",
        "https://x.com/search?q=cats",
        "https://www.reddit.com/r/some_sub/",
        "https://www.facebook.com/watch/",
        "https://www.facebook.com/watch/?ref=tab",
        # A page next to the post, not the post itself
        "https://x.com/some_user/status/1812345678901234567/analytics",
        # A short host without a code
        "https://vm.tiktok.com/",
        # Other hosts
        "https://example.com/p/DAbc_1-xYz",
        "https://notx.com/some_user/status/1812345678901234567",
        "https://x.com.example.com/some_user/status/1812345678901234567",
        "https://example.com./p/DAbc_1-xYz",
        # A host of nothing but the dot
        "https://./some_user/status/1812345678901234567",
        # Subdomains that serve something else
        "https://l.facebook.com/reel/1234567890123456",
        "https://help.instagram.com/p/DAbc_1-xYz",
        "https://ads.tiktok.com/@some.user/video/7412345678901234567",
        "ftp://x.com/some_user/status/1812345678901234567",
    ],
)
def test_page_that_is_not_a_post_of_a_known_platform_is_not_a_link(
    raw: str,
) -> None:
    assert parse_link(raw) is None


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://WWW.Instagram.com/some.user/", "instagram"),
        ("https://youtu.be/dQw4w9WgXcQ", "youtube"),
        ("https://l.facebook.com/l.php", None),
        ("not a url", None),
    ],
)
def test_platform_is_told_by_the_exact_host(
    url: str, expected: Optional[Platform]
) -> None:
    assert detect_platform(url) == expected
