# Standard library imports
import asyncio
import os
from pathlib import Path

# Third-party imports
import pytest

# Local imports
from fetchly.extractors.config import ExtractorsSettings
from fetchly.extractors.workspace import Workspace


def _make_old(directory: Path) -> None:
    # 1970, stale by any age
    os.utime(directory, (0, 0))


def test_purge_removes_only_stale_directories_with_the_literal_prefix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "fetchly.extractors.workspace.extractors_settings",
        ExtractorsSettings(workdir_prefix="job[prod]-"),
    )
    workspace = Workspace(tmp_path, tmp_path / "cookies")
    stale = asyncio.run(workspace.create())
    fresh = asyncio.run(workspace.create())
    # As a glob pattern the prefix would match this name
    lookalike = tmp_path / "jobp-1"
    unrelated = tmp_path / "bot-api"
    lookalike.mkdir()
    unrelated.mkdir()
    for directory in (stale, lookalike, unrelated):
        _make_old(directory)

    asyncio.run(workspace.purge_stale(3600))

    assert set(tmp_path.iterdir()) == {fresh, lookalike, unrelated}


def test_purge_before_the_first_job_leaves_a_missing_root_alone(
    tmp_path: Path,
) -> None:
    # The first job creates the root
    root = tmp_path / "shared"

    asyncio.run(Workspace(root, tmp_path / "cookies").purge_stale(3600))

    assert list(tmp_path.iterdir()) == []
