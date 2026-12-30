"""Check the optional dev integration script without contacting any provider."""

import asyncio
import logging
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


@pytest.mark.parametrize("args", [[], ["--allow-dev"]])
def test_live_suite_requires_explicit_opt_in(tmp_path, args):
    script = Path(__file__).resolve().parents[1] / "test_comprehensive.py"
    result = subprocess.run(
        [sys.executable, str(script), *args],
        cwd=tmp_path,
        env={**os.environ, "USE_KEYRING": "false", "OSM_USE_DEV_API": "false"},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 2
    assert "--allow-dev-writes" in result.stderr
    assert not list(tmp_path.iterdir())


@pytest.fixture
def integration(monkeypatch):
    import test_comprehensive as suite

    def use_test_logger(instance):
        instance.logger = logging.getLogger("test.live_suite")

    monkeypatch.setattr(suite.OSMTestSuite, "setup_logging", use_test_logger)
    monkeypatch.setattr(suite, "config", SimpleNamespace(is_development_api=True))
    for name in (
        "create_changeset",
        "get_changeset",
        "create_osm_node",
        "create_place_from_description",
        "bulk_create_places",
        "close_changeset",
    ):
        monkeypatch.setattr(suite, name, AsyncMock(return_value={"success": True}))
    suite.create_changeset.return_value = {
        "success": True,
        "data": {"changeset_id": 71},
    }
    suite.create_place_from_description.return_value = {
        "success": True,
        "data": {"node_creation": {"success": True}},
    }
    suite.bulk_create_places.return_value = {
        "success": True,
        "data": {"successful_creates": 1},
    }
    return suite


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["no flag", "no auth", "invalid id", "wrong API"])
async def test_live_suite_never_retries_or_writes_without_permission(integration, mode):
    suite = integration
    job = suite.OSMTestSuite(allow_dev_writes=mode != "no flag")
    job.is_authenticated = mode != "no auth"
    if mode == "invalid id":
        suite.create_changeset.return_value = {"success": True, "data": {}}
    if mode == "wrong API":
        suite.config = SimpleNamespace(
            is_development_api=False, current_api_base_url="https://example.test"
        )
        with pytest.raises(SystemExit):
            await job.test_write_operations()
    else:
        await job.test_write_operations()
    assert suite.create_changeset.await_count == int(mode == "invalid id")
    suite.create_osm_node.assert_not_awaited()
    suite.create_place_from_description.assert_not_awaited()
    suite.bulk_create_places.assert_not_awaited()
    suite.close_changeset.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "error", "partial", "cancel"])
async def test_live_suite_closes_its_only_changeset(integration, outcome):
    suite = integration
    job = suite.OSMTestSuite(allow_dev_writes=True)
    job.is_authenticated = True
    if outcome == "cancel":
        suite.create_osm_node.side_effect = asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):
            await job.test_write_operations()
    else:
        if outcome == "error":
            suite.create_osm_node.side_effect = RuntimeError("fixture")
        if outcome == "partial":
            suite.bulk_create_places.return_value["data"]["successful_creates"] = 0
            suite.create_place_from_description.return_value["data"]["node_creation"][
                "success"
            ] = False
        await job.test_write_operations()
        assert (
            sum(not r.success for r in job.results)
            == {"success": 0, "error": 1, "partial": 2}[outcome]
        )
        for operation in (
            suite.create_place_from_description,
            suite.bulk_create_places,
        ):
            operation.assert_awaited_once()
            assert operation.await_args.kwargs["changeset_id"] == 71
    suite.create_changeset.assert_awaited_once()
    suite.get_changeset.assert_awaited_once_with(71)
    assert suite.create_osm_node.await_args.kwargs["changeset_id"] == 71
    suite.close_changeset.assert_awaited_once_with(71)
