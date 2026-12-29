# Standard library imports
import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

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


def _block(header: str) -> str:
    """Lines nested under the only line that reads as the header."""
    lines = _WORKFLOW.read_text(encoding="utf-8").splitlines()
    [start] = [i for i, line in enumerate(lines) if line.strip() == header]
    indent = len(lines[start]) - len(lines[start].lstrip())

    nested = []
    for line in lines[start + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        nested.append(line)

    return textwrap.dedent("\n".join(nested))


def _push_tag(
    folder: Path,
    registry: dict[str, str],
    unavailable: tuple[str, ...] = (),
) -> tuple[int, dict[str, str]]:
    """Exit code of the step for v1.2.0 and the registry after it."""
    docker = folder / "docker"
    docker.write_text(_FAKE_DOCKER.format(python=sys.executable))
    docker.chmod(0o755)
    (folder / "registry.json").write_text(json.dumps(registry))
    (folder / "unavailable.json").write_text(json.dumps(unavailable))

    # GitHub runs a step the same way
    step = subprocess.run(
        ["bash", "-e", "-c", _block("run: |")],
        env={
            "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_REPOSITORY_OWNER": "Example-Owner",
            "GITHUB_SHA": "1a2b3c4d5e6f708192a3b4c5d6e7f8091a2b3c4d",
            "GITHUB_REF_NAME": "v1.2.0",
        },
        check=False,
        timeout=30,
    )

    return step.returncode, json.loads((folder / "registry.json").read_text())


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
    "published",
    [
        pytest.param({f"{_BOT_API}:sha-1a2b3c4": "sha256:b"}, id="no app"),
        pytest.param({f"{_APP}:sha-1a2b3c4": "sha256:a"}, id="no bot-api"),
    ],
)
def test_nothing_is_tagged_when_an_image_of_the_commit_is_missing(
    tmp_path: Path, published: dict[str, str]
) -> None:
    code, registry = _push_tag(tmp_path, published)

    assert code != 0
    assert registry == published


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


def test_job_may_only_write_packages() -> None:
    assert _block("permissions:").split("\n") == ["packages: write"]
