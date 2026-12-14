import json
import os
import sys

import httpx2
import pytest
from conftest import env_for
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from starlette.testclient import TestClient

from arrchimedes import cli
from arrchimedes.config import load
from arrchimedes.server import http_app

ENV = env_for("sonarr")
AUTH = {
    "Authorization": "Bearer " + ENV["ARRCHIMEDES_TOKEN"],
    "Accept": "application/json, text/event-stream",
}


def body(method="tools/list", **params):
    return {"jsonrpc": "2.0", "method": method, "id": 1, "params": params}


def session(env=ENV, handler=lambda req: httpx2.Response(200, json=[{"id": 4, "label": "ok"}])):
    return TestClient(
        http_app(load(env), httpx2.MockTransport(handler)), base_url="http://localhost:8000"
    )


def rpc(client, method="tools/list", **params):
    response = client.post("/mcp", headers=AUTH, json=body(method, **params))
    assert response.status_code == 200
    return response.json()["result"]


@pytest.mark.parametrize("method", ["GET", "POST", "DELETE"])
def test_bearer(method):
    with session() as client:
        for value in ("", "Basic user", "Bearer bad"):
            r = client.request(method, "/mcp", headers={"Authorization": value})
            assert r.status_code == 401 and "Bearer" in r.headers["www-authenticate"]
        assert client.request(method, "/mcp?token=" + ENV["ARRCHIMEDES_TOKEN"]).status_code == 401


def test_boundaries():
    with session() as client:
        assert client.get("/healthz").text == "ok"
        assert client.get("/mcp/").status_code == 404
        for field, value in [("Origin", "https://unknown.invalid"), ("Host", "unknown.invalid")]:
            r = client.post("/mcp", headers={**AUTH, field: value}, json=body())
            assert r.status_code in (400, 403, 421)
        duplicate = [*AUTH.items(), ("Authorization", AUTH["Authorization"])]
        assert client.post("/mcp", headers=duplicate, json=body()).status_code == 401
        assert client.post("/mcp", headers=AUTH, json=body(data="x" * 65536)).status_code == 413


def test_mcp_protocol():
    with session() as client:
        init = rpc(
            client,
            "initialize",
            protocolVersion="2025-06-18",
            capabilities={},
            clientInfo={"name": "test", "version": "1"},
        )
        assert init["serverInfo"]["name"] == "arrchimedes"
        tools = rpc(client)["tools"]
        assert all(t["annotations"]["readOnlyHint"] for t in tools)
        assert all(t["inputSchema"]["additionalProperties"] is False for t in tools)
        assert not any("create_tag" in t["name"] for t in tools)
        result = rpc(client, "tools/call", name="sonarr_tags", arguments={})
        assert json.loads(result["content"][0]["text"]) == [{"id": 4, "label": "ok"}]
        assert rpc(client, "tools/call", name="sonarr_create_tag", arguments={"label": "no"})[
            "isError"
        ]


def test_confirmation_over_http():
    calls = []

    def upstream(request):
        calls.append(request)
        return httpx2.Response(200, json={"label": "test", "id": 3})

    with session(
        {**ENV, "ARRCHIMEDES_WRITES": "sonarr", "ARRCHIMEDES_APPROVAL": "client"}, upstream
    ) as client:
        props = rpc(client, "tools/call", name="sonarr_create_tag", arguments={"label": "test"})
        data = json.loads(props["content"][0]["text"])
        assert data["state"] == "pending" and not calls
        inputs = {"request_id": data["request_id"]}
        outcome = rpc(client, "tools/call", name="arrchimedes_confirm", arguments=inputs)
        assert not outcome["isError"] and len(calls) == 1
        assert rpc(client, "tools/call", name="arrchimedes_confirm", arguments=inputs)["isError"]
        assert len(calls) == 1


def test_host_policy_executes_only_selected_valid_authenticated_writes(tmp_path):
    calls = []
    socket = tmp_path / "operator.sock"

    def upstream(request):
        calls.append(request)
        return httpx2.Response(201, json={"label": "test", "id": 3})

    env = {
        **env_for("sonarr", "radarr"),
        "ARRCHIMEDES_WRITES": "sonarr",
        "ARRCHIMEDES_APPROVAL": "host",
        "ARRCHIMEDES_SOCKET": str(socket),
        "ARRCHIMEDES_TOOLS": "sonarr_create_tag,sonarr_delete_tag,radarr_tags",
    }
    with session(env, upstream) as client:
        assert not socket.exists()
        info = rpc(
            client,
            "initialize",
            protocolVersion="2025-06-18",
            capabilities={},
            clientInfo={"name": "test", "version": "1"},
        )
        assert "Writes execute immediately" in info["instructions"]
        assert "pending" not in info["instructions"]
        tools = {t["name"]: t for t in rpc(client)["tools"]}
        assert set(tools) == set(env["ARRCHIMEDES_TOOLS"].split(","))
        assert tools["radarr_tags"]["annotations"]["readOnlyHint"]
        assert not tools["sonarr_create_tag"]["annotations"]["readOnlyHint"]
        assert not tools["sonarr_create_tag"]["annotations"]["idempotentHint"]
        assert tools["sonarr_delete_tag"]["annotations"]["destructiveHint"]
        assert "immediately" in tools["sonarr_delete_tag"]["description"]
        create = {"name": "sonarr_create_tag", "arguments": {"label": "test"}}
        assert client.post("/mcp", json=body("tools/call", **create)).status_code == 401
        for name, args in [
            ("radarr_create_tag", {"label": "test"}),
            ("sonarr_create_tag", {"label": "test", "approved": True}),
            ("sonarr_delete_tag", {"tag_id": -1}),
            ("sonarr_edit", {"media_id": 1, "monitored": False}),
            ("arrchimedes_confirm", {"request_id": "a" * 32}),
        ]:
            assert rpc(client, "tools/call", name=name, arguments=args)["isError"]
        assert not calls
        outcome = rpc(client, "tools/call", **create)
        assert not outcome["isError"]
        assert json.loads(outcome["content"][0]["text"]) == {"id": 3, "label": "test"}
        assert len(calls) == 1 and calls[0].method == "POST"
        assert json.loads(calls[0].content) == {"label": "test"}


def test_host_policy_alone_grants_no_writes():
    with session({**ENV, "ARRCHIMEDES_APPROVAL": "host"}) as client:
        assert all(t["annotations"]["readOnlyHint"] for t in rpc(client)["tools"])
        assert rpc(client, "tools/call", name="sonarr_create_tag", arguments={"label": "test"})[
            "isError"
        ]


def test_host_does_not_retry_uncertain_writes():
    calls = []

    def upstream(request):
        calls.append(request)
        return httpx2.Response(502)

    with session(
        {**ENV, "ARRCHIMEDES_WRITES": "sonarr", "ARRCHIMEDES_APPROVAL": "host"}, upstream
    ) as client:
        result = rpc(client, "tools/call", name="sonarr_create_tag", arguments={"label": "test"})
        assert result["isError"] and "502" in str(result)
        assert len(calls) == 1


def test_no_upstream_secrets_in_errors():
    def handler(request):
        return httpx2.Response(401, text="private upstream error")

    with session(ENV, handler) as client:
        result = rpc(client, "tools/call", name="sonarr_tags", arguments={})
        assert result["isError"] and "401" in str(result) and "private" not in str(result)


async def test_stdio():
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "arrchimedes.cli", "stdio"], env=env_for("plex")
    )
    async with stdio_client(params) as (rd, wr), ClientSession(rd, wr) as s:
        await s.initialize()
        assert all(t.name.startswith("plex_") for t in (await s.list_tools()).tools)
        assert (await s.call_tool("plex_scan", {"section_id": 1})).is_error


def test_cli(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["arrchimedes", "tools"])
    monkeypatch.setattr(os, "environ", env_for("seerr"))
    cli.main()
    assert "seerr_requests read" in capsys.readouterr().out
    for command in (["serve"], ["approve", "bad"]):
        monkeypatch.setattr(sys, "argv", ["arrchimedes", *command])
        monkeypatch.setattr(os, "environ", {})
        with pytest.raises(SystemExit):
            cli.main()


def test_cli_serve(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["arrchimedes", "serve", "--port", "8080"])
    monkeypatch.setattr(os, "environ", env_for("sonarr"))
    seen = []
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: seen.append(kw))
    cli.main()
    assert seen[0]["port"] == 8080 and not seen[0]["access_log"]


@pytest.mark.parametrize("mode", ["legacy", "auto"])
async def test_official_streamable_http_client(mode):
    from mcp import Client
    from mcp.client.streamable_http import streamable_http_client

    def upstream(request):
        return httpx2.Response(200, json=[{"id": 1, "label": "blue"}])

    app = http_app(load(ENV), httpx2.MockTransport(upstream))
    async with (
        app.router.lifespan_context(app),
        httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), headers=AUTH) as http,
        Client(
            streamable_http_client("http://localhost:8000/mcp", http_client=http),
            mode=mode,
            read_timeout_seconds=5,
        ) as client,
    ):
        assert client.server_info.name == "arrchimedes"
        assert client.protocol_version == ("2025-11-25" if mode == "legacy" else "2026-07-28")
        assert any(t.name == "sonarr_tags" for t in (await client.list_tools()).tools)
        result = await client.call_tool("sonarr_tags", {})
        assert json.loads(result.content[0].text)[0]["label"] == "blue"
