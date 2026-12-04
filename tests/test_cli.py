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
