import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from mcp.types import (
    ElicitationCapability,
    FormElicitationCapability,
    UrlElicitationCapability,
)

from osm_edit_mcp import cli, edit_tools


def test_doctor_reports_expired_oauth_without_secrets(monkeypatch, capsys):
    @asynccontextmanager
    async def client():
        yield None

    async def expired(_client):
        raise PermissionError("OAuth token is expired; authenticate again")

    async def valhalla_status():
        return {"available": False, "http_status": 404}

    monkeypatch.setattr(edit_tools, "get_authenticated_client", client)
    monkeypatch.setattr(edit_tools, "verify_write_identity", expired)
    monkeypatch.setattr(edit_tools, "valhalla_status", valhalla_status)
    monkeypatch.setattr(edit_tools, "_host_supports_form", lambda: None)
    monkeypatch.setattr(
        edit_tools,
        "load_oauth_token",
        lambda: {"access_token": "test-secret", "expires_at": "2026-01-10T00:00:00Z"},
    )
    cli.run(["doctor"])
    output = capsys.readouterr().out
    data = json.loads(output)
    assert data["authentication"]["token_state"] == "expired"
    assert "auth --dev --reauthorize" in output
    assert data["authentication"]["expires_at"] == "2026-01-10T00:00:00Z"
    assert data["production_confirmation"]["host_form_supported"] is None
    assert data["valhalla"]["http_status"] == 404
    assert "test-secret" not in output


@pytest.mark.parametrize(
    ("elicitation", "expected"),
    [
        (None, False),
        (ElicitationCapability(), True),
        (ElicitationCapability(form=FormElicitationCapability()), True),
        (ElicitationCapability(url=UrlElicitationCapability()), False),
    ],
)
def test_host_reports_form_support(monkeypatch, elicitation, expected):
    session = SimpleNamespace(
        client_params=SimpleNamespace(
            capabilities=SimpleNamespace(elicitation=elicitation)
        )
    )
    monkeypatch.setattr(
        edit_tools.mcp, "get_context", lambda: SimpleNamespace(session=session)
    )
    assert edit_tools._host_supports_form() is expected


@pytest.mark.parametrize("profile", ["discovery", "road-inspection"])
def test_read_only_doctor_matches_registration(monkeypatch, capsys, profile):
    def forbidden():
        pytest.fail("read-only profile attempted an unrelated probe")

    async def local():
        return {"available": False, "http_status": 404}

    monkeypatch.setattr(edit_tools.config, "osm_tool_profile", profile)
    monkeypatch.setattr(edit_tools.config, "osm_write_profile", "expert")
    monkeypatch.setattr(
        edit_tools.config,
        "osm_overpass_url",
        "https://osm.example/secret?k=hidden",
    )
    monkeypatch.setattr(edit_tools, "load_oauth_token", forbidden)
    monkeypatch.setattr(edit_tools, "get_authenticated_client", forbidden)
    monkeypatch.setattr(
        edit_tools, "valhalla_status", forbidden if profile == "discovery" else local
    )
    cli.run(["doctor", "--strict"])
    raw = capsys.readouterr().out
    assert "private" not in raw and "secret" not in raw and "hidden" not in raw
    data = json.loads(raw)
    assert data["authentication"]["status"] == "not_required"
    assert data["safe_write_tools"] == data["bus_route_tools"] == data["prompts"] == []
    assert (
        not data["raw_write_tools_registered"]
        and not data["production_confirmation"]["required"]
    )
    assert data["api_target"] is None
    assert data["providers"]["overpass"] == {
        "host": "osm.example",
        "status": "configured",
    }
    if profile == "discovery":
        assert set(data["discovery_tools"]) == edit_tools.DISCOVERY_TOOLS
        assert not data["track_tools"] and data["valhalla"]["status"] == "not_used"
    else:
        assert set(data["track_tools"]) == edit_tools.ROAD_INSPECTION_TOOLS
        assert not data["discovery_tools"] and "nominatim" not in data["providers"]
        assert not data["valhalla"]["available"] and not data["valhalla_required"]


@pytest.mark.parametrize(
    "url", ["no-scheme", "https://[oops", "https://wrong.test:bad"]
)
def test_strict_discovery_doctor_rejects_invalid_configuration_only(
    monkeypatch, capsys, url
):
    monkeypatch.setattr(edit_tools.config, "osm_tool_profile", "discovery")
    monkeypatch.setattr(edit_tools.config, "osm_nominatim_url", url)
    cli.run(["doctor"])
    assert not json.loads(capsys.readouterr().out)["checks_passed"]
    with pytest.raises(SystemExit) as error:
        cli.run(["doctor", "--strict"])
    assert error.value.code == 1
    output = capsys.readouterr().out
    assert "OSM_NOMINATIM_URL" in output and url not in output


@pytest.mark.parametrize(("dev", "flag"), [(True, "--dev"), (False, "--prod")])
def test_strict_doctor_requires_verified_write_identity(monkeypatch, capsys, dev, flag):
    async def offline():
        return {"available": False}

    monkeypatch.setattr(edit_tools.config, "osm_use_dev_api", dev)
    monkeypatch.setattr(edit_tools.config, "osm_require_host_confirmation", False)
    monkeypatch.setattr(edit_tools, "valhalla_status", offline)
    with pytest.raises(SystemExit) as error:
        cli.run(["doctor", "--strict"])
    assert error.value.code == 1
    data = json.loads(capsys.readouterr().out)
    assert f"uvx osm-edit-mcp auth {flag}" in data["next_steps"][0]
    assert data["host_confirmation_required"]["roads_and_node_tags"] is not dev
    assert data["host_confirmation_required"]["poi_and_transit"]
    assert "get_edit_proposal" in data["proposal_tools"]


@pytest.mark.parametrize(
    "field", ["OSM_TOOL_PROFILE", "LOG_LEVEL", "OSM_EDIT_MCP_ENV_FILE"]
)
def test_config_errors_leave_help_and_version_usable(monkeypatch, field):
    import subprocess
    import sys

    monkeypatch.setenv(field, "invalid-secret-value")
    monkeypatch.setenv("OSM_DEV_CLIENT_SECRET", "do-not-print")
    for arg in ("--version", "--help", "doctor"):
        result = subprocess.run(
            [sys.executable, "-m", "osm_edit_mcp.cli", arg],
            capture_output=True,
            text=True,
        )
        assert "invalid-secret-value" not in result.stdout + result.stderr
        assert "do-not-print" not in result.stdout + result.stderr
        assert "Traceback" not in result.stderr
        if arg == "doctor":
            assert (
                result.returncode == 2
                and field in result.stderr
                and result.stdout == ""
            )
        else:
            assert result.returncode == 0 and result.stdout


@pytest.mark.asyncio
@pytest.mark.parametrize(("dev", "flag"), [(True, "--dev"), (False, "--prod")])
async def test_auth_hint_uses_installed_command_for_target(monkeypatch, dev, flag):
    from osm_edit_mcp import read_tools

    monkeypatch.setattr(read_tools.config, "osm_use_dev_api", dev)
    auth = await read_tools.check_authentication()
    assert not auth["success"]
    assert f"uvx osm-edit-mcp auth {flag}" in auth["message"]
    assert "oauth_auth.py" not in auth["message"]


def test_lazy_public_import_still_returns_registered_server():
    from osm_edit_mcp import mcp
    from osm_edit_mcp.server import mcp as server

    assert mcp is server


def test_cli_checks_real_provider_settings_before_importing_tools(monkeypatch, capsys):
    import subprocess
    import sys

    monkeypatch.setenv("OSM_TOOL_PROFILE", "discovery")
    monkeypatch.setenv("OSM_OVERPASS_URL", "https://user:secret@osm.example/hidden")
    result = subprocess.run(
        [sys.executable, "-m", "osm_edit_mcp.cli", "doctor", "--strict"],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert (
        "secret" not in result.stdout + result.stderr
        and "Traceback" not in result.stderr
    )
    info = json.loads(result.stdout)
    assert not info["checks_passed"] and "OSM_OVERPASS_URL" in info["next_steps"][0]


@pytest.mark.asyncio
async def test_check_authentication_rejects_expired_record_locally(monkeypatch):
    from osm_edit_mcp import read_tools

    monkeypatch.setattr(
        read_tools,
        "load_oauth_token",
        lambda: {"access_token": "expired", "expires_at": 1},
    )
    monkeypatch.setattr(
        read_tools,
        "get_authenticated_client",
        lambda: pytest.fail("unexpected API call"),
    )
    result = await read_tools.check_authentication()
    assert not result["success"] and not result["authenticated"]
    assert "auth --dev --reauthorize" in result["message"]
