# Standard library imports
import os
import subprocess
from pathlib import Path
from typing import Optional

# Third-party imports
import pytest

_SCRIPT = Path(__file__).resolve().parents[1] / "docker/release.sh"

_APP = "ghcr.io/example-owner/fetchly-app:v1.2.0"
_BOT_API = "ghcr.io/example-owner/fetchly-bot-api:v1.2.0"

# Stands in for docker, no container of the stack is running
# `published` has a line per image: the ref and the second it appears
# Every other command is recorded with its second and fails
# so the script never goes past the pull
_FAKE_DOCKER = """\
#!/bin/sh
cd "$(dirname "$0")" || exit 9
now=$(cat clock)
case "$*" in
    "compose ps -q gateway") exit 0 ;;
    "manifest inspect "*)
        second=$(sed -n "s|^$3 ||p" published)
        [ -n "$second" ] && [ "$now" -ge "$second" ] && exit 0
        echo "manifest unknown" >&2
        ;;
    *) echo "$now $*" >>calls ;;
esac
exit 1
"""

# Moves the clock instead of waiting
_FAKE_SLEEP = """\
#!/bin/sh
cd "$(dirname "$0")" || exit 9
echo "$(($(cat clock) + $1))" >clock
"""

_FAKE_DATE = """\
#!/bin/sh
cat "$(dirname "$0")/clock"
"""


def _run(
    folder: Path,
    mode: str,
    published: dict[str, int],
    env: Optional[dict[str, str]] = None,
    dotenv: str = "",
) -> tuple[subprocess.CompletedProcess[str], list[str], int]:
    """The finished script, the docker commands and the seconds it waited."""
    programs = folder / "bin"
    programs.mkdir()
    for name, text in (
        ("docker", _FAKE_DOCKER),
        ("sleep", _FAKE_SLEEP),
        ("date", _FAKE_DATE),
    ):
        (programs / name).write_text(text)
        (programs / name).chmod(0o755)
    (programs / "clock").write_text("0")
    (programs / "calls").touch()
    (programs / "published").write_text(
        "".join(f"{ref} {second}\n" for ref, second in published.items())
    )

    # The script reads .env and writes backups where it is started
    host = folder / "host"
    host.mkdir()
    (host / ".env").write_text(dotenv)
    done = subprocess.run(
        ["sh", str(_SCRIPT), mode, "v1.2.0"],
        cwd=host,
        env={
            "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
            "IMAGE_PREFIX": "ghcr.io/example-owner/",
            **(env or {}),
        },
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    return (
        done,
        (programs / "calls").read_text().splitlines(),
        int((programs / "clock").read_text()),
    )


@pytest.mark.parametrize(
    ("published", "pull"),
    [
        pytest.param(
            {_APP: 0, _BOT_API: 0},
            "0 compose pull gateway bot-api",
            id="both are there",
        ),
        pytest.param(
            {_APP: 300, _BOT_API: 0},
            "300 compose pull gateway bot-api",
            id="app is late",
        ),
        pytest.param(
            {_APP: 900, _BOT_API: 1500},
            "1500 compose pull gateway bot-api",
            id="both are late",
        ),
    ],
)
def test_release_pulls_once_both_images_are_published(
    tmp_path: Path, published: dict[str, int], pull: str
) -> None:
    _, calls, _ = _run(tmp_path, "release", published)

    assert calls == [pull]


@pytest.mark.parametrize(
    "published",
    [
        pytest.param({_BOT_API: 0}, id="no app"),
        pytest.param({_APP: 0}, id="no bot-api"),
        # The second image does not get a wait of its own
        pytest.param({_APP: 1200}, id="late app, no bot-api"),
    ],
)
def test_release_changes_nothing_when_an_image_never_appears(
    tmp_path: Path, published: dict[str, int]
) -> None:
    done, calls, waited = _run(tmp_path, "release", published)

    assert done.returncode != 0
    assert calls == []
    assert waited == 1800
    assert "Nothing was changed, the services run as before" in done.stderr


@pytest.mark.parametrize(
    ("env", "dotenv", "expected"),
    [
        pytest.param({"DEPLOY_IMAGE_WAIT_SECONDS": "60"}, "", 60, id="env"),
        pytest.param({}, "DEPLOY_IMAGE_WAIT_SECONDS=60\n", 60, id="file"),
        pytest.param(
            {"DEPLOY_IMAGE_WAIT_SECONDS": "60"},
            "DEPLOY_IMAGE_WAIT_SECONDS=120\n",
            60,
            id="env wins over file",
        ),
        pytest.param({"DEPLOY_IMAGE_WAIT_SECONDS": "0"}, "", 0, id="no wait"),
        # Not an octal number
        pytest.param(
            {"DEPLOY_IMAGE_WAIT_SECONDS": "090"}, "", 90, id="leading zero"
        ),
    ],
)
def test_wait_for_the_images_lasts_as_long_as_the_setting_says(
    tmp_path: Path, env: dict[str, str], dotenv: str, expected: int
) -> None:
    done, calls, waited = _run(tmp_path, "release", {}, env=env, dotenv=dotenv)

    assert done.returncode != 0
    assert calls == []
    assert waited == expected


def test_rollback_does_not_wait_for_the_registry(tmp_path: Path) -> None:
    _, calls, _ = _run(tmp_path, "rollback", {})

    assert calls[-1] == "0 compose pull gateway bot-api"


@pytest.mark.parametrize(
    "name", ["DEPLOY_READY_WAIT_SECONDS", "DEPLOY_IMAGE_WAIT_SECONDS"]
)
@pytest.mark.parametrize("value", ["soon", "10m", "-5", "1.5"])
def test_wait_that_is_not_a_whole_number_is_refused(
    tmp_path: Path, name: str, value: str
) -> None:
    done, calls, _ = _run(
        tmp_path, "release", {_APP: 0, _BOT_API: 0}, env={name: value}
    )

    assert done.returncode == 2
    assert name in done.stderr
    assert calls == []
