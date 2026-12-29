# Standard library imports
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Optional

# Third-party imports
import pytest

_WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github/workflows/version.yml"
)

_APP = "ghcr.io/example-owner/fetchly-app"
_BOT_API = "ghcr.io/example-owner/fetchly-bot-api"

# The two images as the release workflow leaves them, before any version
_RELEASED = {
    f"{_APP}:sha-1a2b3c4": "sha256:app-new",
    f"{_BOT_API}:sha-1a2b3c4": "sha256:bot-api-new",
}

# Stands in for docker, the registry is a JSON file of ref to digest
_FAKE_DOCKER = """\
#!{python}
import json
import sys
from pathlib import Path

folder = Path(__file__).parent
registry = json.loads((folder / "registry.json").read_text())
unavailable = json.loads((folder / "unavailable.json").read_text())
# Images still being built: ref to the second they appear and the digest
late = json.loads((folder / "late.json").read_text())
waited = int((folder / "waited").read_text())
registry |= {{
    ref: digest for ref, (second, digest) in late.items() if waited >= second
}}

match sys.argv[1:]:
    case ["buildx", "imagetools", "inspect", ref, "--format", _]:
        if ref in unavailable:
            sys.exit(f"ERROR: HEAD {{ref}}: 503 Service Unavailable")
        if ref not in registry:
            sys.exit(f"ERROR: {{ref}}: not found")
        print(registry[ref])
    case ["buildx", "imagetools", "create", "--tag", target, source]:
        if source not in registry:
            sys.exit(f"ERROR: {{source}}: not found")
        registry[target] = registry[source]
        (folder / "registry.json").write_text(json.dumps(registry))
    case other:
        sys.exit(f"unexpected docker command: {{other}}")
"""

# A bash function that moves the clock of the step instead of waiting
_FAKE_SLEEP = """() {
    SECONDS=$((SECONDS + $1))
    echo "$(($(cat "$CLOCK") + $1))" >"$CLOCK"
}"""

# Stands in for gh, the releases of GitHub are a JSON file
_FAKE_GH = """\
#!{python}
import argparse
import json
import os
import sys
from pathlib import Path

parser = argparse.ArgumentParser()
commands = parser.add_subparsers(dest="command", required=True)
view = commands.add_parser("view")
# Without a tag gh shows the latest release
view.add_argument("tag", nargs="?")
create = commands.add_parser("create")
create.add_argument("tag")
create.add_argument("--verify-tag", action="store_true")
create.add_argument("--generate-notes", action="store_true")
for command in (view, create):
    command.add_argument("--repo", "-R", required=True)

if sys.argv[1] != "release":
    sys.exit(f"unexpected gh command: {{sys.argv[1:]}}")
args = parser.parse_args(sys.argv[2:])
if not os.environ.get("GH_TOKEN") and not os.environ.get("GITHUB_TOKEN"):
    sys.exit("gh: set the GH_TOKEN environment variable")

folder = Path(__file__).parent
releases = json.loads((folder / "releases.json").read_text())
found = [
    release
    for release in releases
    if release["repo"] == args.repo and args.tag in (None, release["tag"])
]

if args.command == "view":
    sys.exit(None if found else "release not found")
if found or (folder / "create-fails").exists():
    sys.exit("HTTP 422: Validation Failed")
releases.append(
    {{
        "repo": args.repo,
        "tag": args.tag,
        "verify_tag": args.verify_tag,
        "generate_notes": args.generate_notes,
    }}
)
(folder / "releases.json").write_text(json.dumps(releases))
"""


def _block(*headers: str) -> str:
    """Lines nested under the headers, each looked up inside the previous."""
    text = _WORKFLOW.read_text(encoding="utf-8")
    for header in headers:
        text = _nested(text, header)

    return text


def _nested(text: str, header: str) -> str:
    """Lines nested under the only line of the text that is the header."""
    lines = text.splitlines()
    [start] = [i for i, line in enumerate(lines) if line.strip() == header]
    indent = len(lines[start]) - len(lines[start].lstrip())

    nested = []
    for line in lines[start + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        nested.append(line)

    return textwrap.dedent("\n".join(nested))


def _declared(job: str) -> dict[str, str]:
    """Variables that the workflow hands over to the steps of the job."""
    return dict(re.findall(r"^ *([A-Z_]+): (.+)$", _block(job), re.M))


def _push_tag(
    folder: Path,
    registry: dict[str, str],
    unavailable: tuple[str, ...] = (),
    late: Optional[dict[str, tuple[int, str]]] = None,
) -> tuple[int, dict[str, str]]:
    """Exit code of the step for v1.2.0 and the registry after it."""
    docker = folder / "docker"
    docker.write_text(_FAKE_DOCKER.format(python=sys.executable))
    docker.chmod(0o755)
    (folder / "registry.json").write_text(json.dumps(registry))
    (folder / "unavailable.json").write_text(json.dumps(unavailable))
    (folder / "late.json").write_text(json.dumps(late or {}))
    (folder / "waited").write_text("0")

    # GitHub runs a step the same way
    step = subprocess.run(
        ["bash", "-e", "-c", _block("name-the-images:", "run: |")],
        env={
            **_declared("name-the-images:"),
            "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
            # Bash takes a function from the environment under this name
            "BASH_FUNC_sleep%%": _FAKE_SLEEP,
            "CLOCK": str(folder / "waited"),
            "GITHUB_REPOSITORY_OWNER": "Example-Owner",
            "GITHUB_SHA": "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
            "GITHUB_REF_NAME": "v1.2.0",
        },
        check=False,
        timeout=30,
    )

    return step.returncode, json.loads((folder / "registry.json").read_text())


def _release(tag: str) -> dict[str, object]:
    """A release as the fake gh keeps it."""
    return {
        "repo": "Example-Owner/fetchly",
        "tag": tag,
        "verify_tag": True,
        "generate_notes": True,
    }


def _publish(
    folder: Path, releases: list[dict[str, object]], create_fails: bool = False
) -> tuple[int, list[dict[str, object]]]:
    """Exit code of the step for v1.2.0 and the releases after it."""
    gh = folder / "gh"
    gh.write_text(_FAKE_GH.format(python=sys.executable))
    gh.chmod(0o755)
    (folder / "releases.json").write_text(json.dumps(releases))
    if create_fails:
        (folder / "create-fails").touch()

    step = subprocess.run(
        ["bash", "-e", "-c", _block("publish-the-release:", "run: |")],
        env={
            # gh gets a token only if the workflow hands it over
            **_declared("publish-the-release:"),
            "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_REPOSITORY": "Example-Owner/fetchly",
            "GITHUB_REF_NAME": "v1.2.0",
        },
        check=False,
        timeout=30,
    )

    return step.returncode, json.loads((folder / "releases.json").read_text())


@pytest.mark.parametrize(
    "tagged_before",
    [
        pytest.param({}, id="first run"),
        pytest.param(
            {f"{_APP}:v1.2.0": "sha256:app-new"}, id="re-run of a half"
        ),
        pytest.param(
            {
                f"{_APP}:v1.2.0": "sha256:app-new",
                f"{_BOT_API}:v1.2.0": "sha256:bot-api-new",
            },
            id="re-run of the whole",
        ),
    ],
)
def test_version_names_both_images_of_the_commit(
    tmp_path: Path, tagged_before: dict[str, str]
) -> None:
    code, registry = _push_tag(tmp_path, _RELEASED | tagged_before)

    assert code == 0
    assert registry == {
        "ghcr.io/example-owner/fetchly-app:sha-1a2b3c4": "sha256:app-new",
        "ghcr.io/example-owner/fetchly-app:v1.2.0": "sha256:app-new",
        "ghcr.io/example-owner/fetchly-bot-api:sha-1a2b3c4": (
            "sha256:bot-api-new"
        ),
        "ghcr.io/example-owner/fetchly-bot-api:v1.2.0": "sha256:bot-api-new",
    }


@pytest.mark.parametrize(
    ("app_second", "bot_api_second"),
    [
        pytest.param(300, 0, id="app is late"),
        pytest.param(0, 300, id="bot-api is late"),
        pytest.param(900, 1500, id="both are late"),
    ],
)
def test_version_names_the_images_that_appear_during_the_wait(
    tmp_path: Path, app_second: int, bot_api_second: int
) -> None:
    code, registry = _push_tag(
        tmp_path,
        {},
        late={
            f"{_APP}:sha-1a2b3c4": (app_second, "sha256:app-new"),
            f"{_BOT_API}:sha-1a2b3c4": (bot_api_second, "sha256:bot-api-new"),
        },
    )

    assert code == 0
    assert registry == {
        "ghcr.io/example-owner/fetchly-app:sha-1a2b3c4": "sha256:app-new",
        "ghcr.io/example-owner/fetchly-app:v1.2.0": "sha256:app-new",
        "ghcr.io/example-owner/fetchly-bot-api:sha-1a2b3c4": (
            "sha256:bot-api-new"
        ),
        "ghcr.io/example-owner/fetchly-bot-api:v1.2.0": "sha256:bot-api-new",
    }


@pytest.mark.parametrize(
    ("published", "late"),
    [
        pytest.param({f"{_BOT_API}:sha-1a2b3c4": "sha256:b"}, {}, id="no app"),
        pytest.param({f"{_APP}:sha-1a2b3c4": "sha256:a"}, {}, id="no bot-api"),
        # The second image does not get a wait of its own
        pytest.param(
            {},
            {f"{_APP}:sha-1a2b3c4": (1200, "sha256:a")},
            id="late app, no bot-api",
        ),
    ],
)
def test_nothing_is_tagged_when_an_image_of_the_commit_never_appears(
    tmp_path: Path,
    published: dict[str, str],
    late: dict[str, tuple[int, str]],
) -> None:
    code, registry = _push_tag(tmp_path, published, late=late)

    assert code != 0
    assert registry == published
    assert (tmp_path / "waited").read_text().strip() == "1800"


def test_job_outlives_the_wait_for_the_images() -> None:
    job = _block("name-the-images:")
    [minutes] = re.findall(r"^timeout-minutes: (\d+)$", job, re.M)

    # The wait of 1800 s takes 30 of them
    assert int(minutes) > 30


@pytest.mark.parametrize("image", [_APP, _BOT_API])
def test_nothing_is_tagged_when_the_version_names_another_commit(
    tmp_path: Path, image: str
) -> None:
    before = _RELEASED | {f"{image}:v1.2.0": "sha256:old"}

    code, registry = _push_tag(tmp_path, before)

    assert code != 0
    assert registry == before


def test_version_is_not_overwritten_when_the_registry_fails_to_show_it(
    tmp_path: Path,
) -> None:
    before = _RELEASED | {f"{_APP}:v1.2.0": "sha256:old"}

    code, registry = _push_tag(
        tmp_path, before, unavailable=(f"{_APP}:v1.2.0",)
    )

    assert code != 0
    assert registry == before


@pytest.mark.parametrize(
    ("tag", "starts"),
    [
        ("v1.2.0", True),
        ("v10.20.30", True),
        ("v1.2", False),
        ("v1.2.0-rc1", False),
        ("v1.2.0.1", False),
        ("1.2.0", False),
        ("sha-1a2b3c4", False),
    ],
)
def test_only_a_full_version_tag_starts_the_workflow(
    tag: str, starts: bool
) -> None:
    trigger = _block("on:")
    # In a filter of GitHub a dot is literal and * stops at a slash
    patterns = [
        pattern.replace(".", r"\.").replace("*", "[^/]*")
        for pattern in re.findall(r"[\"']([^\"']+)[\"']", trigger)
    ]

    # No other event and no branch
    assert re.findall(r"^\s*([\w-]+):", trigger, re.M) == ["push", "tags"]
    assert any(re.fullmatch(p, tag) for p in patterns) is starts


@pytest.mark.parametrize(
    ("job", "permissions"),
    [
        ("name-the-images:", ["packages: write"]),
        ("publish-the-release:", ["contents: write"]),
    ],
)
def test_job_has_a_single_permission(job: str, permissions: list[str]) -> None:
    assert _block(job, "permissions:").splitlines() == permissions


def test_workflow_itself_gives_no_permission() -> None:
    lines = _WORKFLOW.read_text(encoding="utf-8").splitlines()

    assert "permissions: {}" in lines


def test_release_waits_for_the_images_to_be_named() -> None:
    job = _block("publish-the-release:")

    # An if such as always() would start the job after a failure too
    assert re.findall(r"^(?:needs|if):.*", job, re.M) == [
        "needs: name-the-images"
    ]


def test_version_gets_a_release_next_to_the_previous_one(
    tmp_path: Path,
) -> None:
    code, releases = _publish(tmp_path, [_release("v1.1.0")])

    assert code == 0
    assert releases == [
        _release("v1.1.0"),
        {
            "repo": "Example-Owner/fetchly",
            "tag": "v1.2.0",
            "verify_tag": True,
            "generate_notes": True,
        },
    ]


def test_rerun_keeps_the_release_that_exists(tmp_path: Path) -> None:
    code, releases = _publish(tmp_path, [_release("v1.2.0")])

    assert code == 0
    assert releases == [_release("v1.2.0")]


def test_step_fails_when_the_release_is_not_created(tmp_path: Path) -> None:
    code, releases = _publish(tmp_path, [], create_fails=True)

    assert code != 0
    assert releases == []
