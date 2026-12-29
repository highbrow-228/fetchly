# Standard library imports
import ast
from collections.abc import Iterator
from pathlib import Path

# Third-party imports
import pytest

_ROOT = Path(__file__).resolve().parents[1] / "src" / "fetchly"

# A package may import only from packages of a strictly lower rank
_RANKS = {
    # The package root runs before everything else and imports nothing
    "__init__": -1,
    "domain": 0,
    "platforms": 1,
    "config": 1,
    "telemetry": 2,
    "queue": 2,
    "ratelimit": 2,
    "links": 2,
    "redis_client": 2,
    "botapi": 2,
    "db": 3,
    "readiness": 3,
    "cache": 4,
    "extractors": 5,
    "materials": 6,
    "fallback": 6,
    "resources": 7,
    "gateway": 8,
    "worker": 8,
}


def _sources() -> Iterator[tuple[str, Path]]:
    """Every source file with the package it belongs to."""
    for path in sorted(_ROOT.rglob("*.py")):
        relative = path.relative_to(_ROOT)
        if relative.parts[:2] != ("db", "migrations"):
            yield relative.with_suffix("").parts[0], path


def _imported_modules(path: Path) -> Iterator[str]:
    """Absolute names of what a file imports, also inside functions."""
    parents = ("fetchly", *path.relative_to(_ROOT).parent.parts)

    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # One dot is the package of the file, each next one its parent
            base = parents[: len(parents) + 1 - node.level]
            prefix = [*base] if node.level else []
            if node.module:
                prefix.append(node.module)

            yield from (".".join([*prefix, a.name]) for a in node.names)


def _imports() -> list[tuple[str, str, str]]:
    """Package, file and imported name of imports between packages."""
    return [
        (package, str(path.relative_to(_ROOT)), name)
        for package, path in _sources()
        for name in _imported_modules(path)
        if name.startswith("fetchly.") and name.split(".")[1] != package
    ]


def test_every_package_has_a_rank() -> None:
    assert {package for package, _ in _sources()} == set(_RANKS)


def test_packages_import_only_from_lower_ranks() -> None:
    wrong = [
        f"{file} imports {name}"
        for package, file, name in _imports()
        # An unknown package is never below the importing one
        if _RANKS.get(name.split(".")[1], 99) >= _RANKS.get(package, -1)
    ]

    assert not wrong, "\n".join(wrong)


@pytest.mark.parametrize(
    ("package", "allowed"),
    [("domain", set()), ("platforms", {"domain"})],
)
def test_lowest_packages_import_nothing_else_of_the_service(
    package: str, allowed: set[str]
) -> None:
    imported = {
        name.split(".")[1]
        for importer, _, name in _imports()
        if importer == package
    }

    assert imported == allowed
