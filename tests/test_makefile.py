# Standard library imports
import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

# Third-party imports
import pytest

_MAKEFILE = Path(__file__).resolve().parents[1] / "Makefile"

# Stands in for git, only the commands that change something are recorded
# `remote-tags` has a line per tag that GitHub knows
_FAKE_GIT = """\
#!/bin/sh
cd "$(dirname "$0")" || exit 9
case $1 in
    ls-remote)
        for ref; do :; done
        grep -qxF "$ref" remote-tags || exit 2
        ;;
    log) ;;
    *) echo "${RUN_AS:-caller}: git $*" >>events ;;
esac
if [ "$1" = push ] && [ -e push-fails ]; then exit 1; fi
"""

# Stands in for sudo -u <user> -H <command>
_FAKE_SUDO = """\
#!/bin/sh
[ "$1 $3" = "-u -H" ] || exit 9
RUN_AS=$2
export RUN_AS
shift 3
exec "$@"
"""

# Takes the place of docker/release.sh
_FAKE_SCRIPT = """\
echo "script $*" >>bin/events
"""


def _release(
    folder: Path,
    version: str,
    remote_tags: str = "",
    push_fails: bool = False,
    env: Optional[dict[str, str]] = None,
) -> tuple[int, list[str]]:
    """Exit code of `make release` in a copy and what it has done."""
    programs = folder / "bin"
    programs.mkdir()
    for name, text in (("git", _FAKE_GIT), ("sudo", _FAKE_SUDO)):
        (programs / name).write_text(text)
        (programs / name).chmod(0o755)
    (programs / "remote-tags").write_text(remote_tags)
    (programs / "events").touch()
    if push_fails:
        (programs / "push-fails").touch()

    shutil.copy(_MAKEFILE, folder / "Makefile")
    (folder / "docker").mkdir()
    (folder / "docker/release.sh").write_text(_FAKE_SCRIPT)
    done = subprocess.run(
        ["make", "release", f"VERSION={version}"],
        cwd=folder,
        env={
            "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
            **(env or {}),
        },
        check=False,
        timeout=30,
    )

    return done.returncode, (programs / "events").read_text().splitlines()


def test_release_first_publishes_a_version_that_github_does_not_know(
    tmp_path: Path,
) -> None:
    code, events = _release(
        tmp_path, "v1.0.2", remote_tags="refs/tags/v1.0.1\n"
    )

    assert code == 0
    assert events == [
        "caller: git fetch origin main",
        "caller: git tag v1.0.2 FETCH_HEAD",
        "caller: git push origin v1.0.2",
        "script release v1.0.2",
    ]


@pytest.mark.parametrize(
    ("version", "remote_tags", "expected"),
    [
        pytest.param(
            "v1.0.2",
            "refs/tags/v1.0.2\n",
            "script release v1.0.2",
            id="known version",
        ),
        pytest.param(
            "sha-1a2b3c4",
            "",
            "script release sha-1a2b3c4",
            id="commit without a version",
        ),
    ],
)
def test_release_tags_nothing_when_there_is_no_version_to_publish(
    tmp_path: Path, version: str, remote_tags: str, expected: str
) -> None:
    code, events = _release(tmp_path, version, remote_tags=remote_tags)

    assert code == 0
    assert events == [expected]


def test_release_stops_when_the_tag_is_not_pushed(tmp_path: Path) -> None:
    code, events = _release(tmp_path, "v1.0.2", push_fails=True)

    assert code != 0
    # A tag left behind would refuse the next try
    assert events == [
        "caller: git fetch origin main",
        "caller: git tag v1.0.2 FETCH_HEAD",
        "caller: git push origin v1.0.2",
        "caller: git tag -d v1.0.2",
    ]


def test_git_runs_as_the_calling_user_under_sudo(tmp_path: Path) -> None:
    code, events = _release(tmp_path, "v1.0.2", env={"SUDO_USER": "alice"})

    assert code == 0
    assert events == [
        "alice: git fetch origin main",
        "alice: git tag v1.0.2 FETCH_HEAD",
        "alice: git push origin v1.0.2",
        "script release v1.0.2",
    ]
