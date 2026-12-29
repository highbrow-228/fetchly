# Third-party imports
import pytest

# Local imports
from fetchly.extractors.caption import build_caption
from fetchly.extractors.config import ExtractorsSettings
from fetchly.links.enums import Platform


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
