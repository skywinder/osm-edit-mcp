"""Validate source-archive safety checks used by CI and release jobs."""

from __future__ import annotations

import io
import tarfile
from pathlib import Path

import pytest

from scripts.check_release_artifacts import (
    forbidden_payloads,
    validate_sdist,
    validate_source_archive,
)

REQUIRED_SOURCE_FILES = {
    ".env.example",
    "LICENSE",
    "README.md",
    "lhm.plugin.json",
    "pyproject.toml",
    "src/osm_edit_mcp/server.py",
    "uv.lock",
}
SDIST_TEST_HELPERS = {
    "oauth_auth.py",
    "scripts/check_lobehub_manifest.py",
    "scripts/check_mcp_connection.py",
    "scripts/check_release_artifacts.py",
    "scripts/security_audit.py",
    "test_comprehensive.py",
    "web_server.py",
}


def _write_archive(path: Path, names: set[str]) -> None:
    with tarfile.open(path, "w:gz" if path.suffix == ".gz" else "w") as archive:
        for name in sorted(names):
            payload = (
                b"Name: osm-edit-mcp\nVersion: 0.2.1\n"
                if name == "PKG-INFO"
                else b"release-test\n"
            )
            member = tarfile.TarInfo(f"osm-edit-mcp-0.2.1/{name}")
            member.size = len(payload)
            archive.addfile(member, io.BytesIO(payload))


def test_forbidden_payloads_cover_local_and_generated_state() -> None:
    names = {
        ".env",
        ".env.example",
        ".env.production",
        ".claude/settings.local.json",
        "dist/old.whl",
        "private/survey.GPX",
        "private/signing.pem",
        "state/proposals.sqlite3",
        "state/proposals.sqlite3-wal",
    }

    assert forbidden_payloads(names) == [
        ".claude/settings.local.json",
        ".env",
        ".env.production",
        "dist/old.whl",
        "private/signing.pem",
        "private/survey.GPX",
        "state/proposals.sqlite3",
        "state/proposals.sqlite3-wal",
    ]


def test_clean_rooted_source_archive_is_accepted(tmp_path: Path) -> None:
    archive = tmp_path / "source.tar"
    _write_archive(archive, REQUIRED_SOURCE_FILES)

    validate_source_archive(archive)


def test_source_archive_rejects_sqlite_sidecar(tmp_path: Path) -> None:
    archive = tmp_path / "source.tar"
    _write_archive(archive, REQUIRED_SOURCE_FILES | {"state/proposals.sqlite3-wal"})

    with pytest.raises(SystemExit, match="source archive contains forbidden files"):
        validate_source_archive(archive)


@pytest.mark.parametrize("missing", sorted(SDIST_TEST_HELPERS))
def test_sdist_requires_helpers_used_by_bundled_tests(
    tmp_path: Path, missing: str
) -> None:
    archive = tmp_path / "dist.tar.gz"
    project = {"name": "osm-edit-mcp", "version": "0.2.1"}
    names = SDIST_TEST_HELPERS | {
        "PKG-INFO",
        "lhm.plugin.json",
        "src/osm_edit_mcp/server.py",
    }
    _write_archive(archive, names)
    validate_sdist(archive, project)

    _write_archive(archive, names - {missing})
    with pytest.raises(SystemExit, match="sdist is missing test helper") as error:
        validate_sdist(archive, project)
    assert missing in str(error.value)
