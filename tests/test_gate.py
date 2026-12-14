import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path

import httpx2
import pytest
from conftest import env_for

from arrchimedes import cli
from arrchimedes.approval import Gate
from arrchimedes.client import Problem
from arrchimedes.config import load
from arrchimedes.services import build


@pytest.fixture
async def gate(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def mock(request):
        return httpx2.Response(200, json={"label": "ok", "id": 4})

    env = {**env_for("sonarr"), "ARRCHIMEDES_WRITES": "sonarr", "ARRCHIMEDES_SOCKET": "s"}
    catalog = build(load(env), httpx2.MockTransport(mock))
    yield Gate(catalog)
    await catalog.close()


async def stage(gate):
    return await gate.call("sonarr_create_tag", {"label": "ok"})


async def test_replay_and_immutable_preview(gate):
    proposal = await stage(gate)
    proposal["arguments"]["label"] = "different"
    rid = proposal["request_id"]
    assert (await stage(gate))["request_id"] == rid
    assert gate.preview(rid)["arguments"] == {"label": "ok"}
    with pytest.raises(Problem, match="unavailable"):
        await gate.call("arrchimedes_confirm", {"request_id": rid})
    results = await asyncio.gather(
        gate.decide(rid, True), gate.decide(rid, True), return_exceptions=True
    )
    assert results[0]["state"] == "submitted" and isinstance(results[1], Problem)
    assert (await gate.call("arrchimedes_status", {"request_id": rid}))["state"] == "submitted"


async def test_client_confirmation(gate):
    gate.policy = "client"
    rid = (await stage(gate))["request_id"]
    with pytest.raises(Problem, match="Supply only"):
        await gate.call("arrchimedes_confirm", {"request_id": rid, "overrides": {"label": "no"}})
    assert (await gate.call("arrchimedes_status", {"request_id": rid}))["state"] == "pending"
    assert (await gate.call("arrchimedes_cancel", {"request_id": rid}))["state"] == "rejected"
    rid = (await stage(gate))["request_id"]
    assert (await gate.call("arrchimedes_confirm", {"request_id": rid}))["result"]["id"] == 4


async def test_expired_and_capacity(gate):
    rid = (await stage(gate))["request_id"]
    gate.pending[rid] = replace(gate.pending[rid], expires=0)
    with pytest.raises(Problem, match="expired"):
        await gate.decide(rid, True)
    for i in range(100):
        gate.stage("sonarr_create_tag", {"label": str(i)})
    with pytest.raises(Problem, match="Too many"):
        await stage(gate)


async def test_no_retry_on_ambiguous_error(all_tools):
    catalog, requests, responses = all_tools
    gate = Gate(catalog)
    rid = (await stage(gate))["request_id"]
    responses.append(httpx2.Response(502, text="bad"))
    with pytest.raises(Problem, match="HTTP 502"):
        await gate.decide(rid, True)
    assert (await gate.call("arrchimedes_status", {"request_id": rid}))[
        "state"
    ] == "outcome unknown"
    with pytest.raises(Problem):
        await gate.decide(rid, True)
    assert len(requests) == 1


async def test_cli_socket(gate, monkeypatch, capsys):
    path = Path(gate.catalog.settings.socket)
    monkeypatch.setenv("ARRCHIMEDES_SOCKET", str(path))
    async with gate.listen():
        assert (await asyncio.to_thread(path.stat)).st_mode & 0o777 == 0o600
        rid = (await stage(gate))["request_id"]
        await asyncio.to_thread(cli.operator, "pending", "-")
        assert json.loads(capsys.readouterr().out)[0]["request_id"] == rid
        monkeypatch.setattr(sys, "argv", ["arrchimedes", "approve", rid])
        monkeypatch.setattr("builtins.input", lambda prompt: "approve")
        await asyncio.to_thread(cli.main)
        assert "submitted" in capsys.readouterr().out
        with pytest.raises(SystemExit):
            await asyncio.to_thread(cli.operator, "reject", rid)
        rid = (await stage(gate))["request_id"]
        await asyncio.to_thread(cli.operator, "reject", rid)
        assert "rejected" in capsys.readouterr().out
    assert not await asyncio.to_thread(path.exists)


async def test_insecure_socket_directory(gate):
    Path(gate.catalog.settings.socket).parent.chmod(0o755)
    with pytest.raises(ValueError, match="private"):
        async with gate.listen():
            pytest.fail("unsafe permissions")


@pytest.mark.parametrize(
    "name,params",
    [
        ("sonarr_library", {"limit": 51}),
        ("sonarr_library", {"monitored": "false"}),
        ("radarr_remove", {"item_id": "../command"}),
        ("qbittorrent_delete", {"torrent_hash": "all"}),
        ("seerr_manage_request", {"request_id": 0, "operation": "delete"}),
        ("plex_rate", {"rating_key": 1, "rating": 11}),
        ("sabnzbd_job", {"job_id": "all", "operation": "delete"}),
        ("tautulli_delete_history", {"row_ids": []}),
        ("sonarr_library", {"url": "http://x"}),
        ("sonarr_command", {"item_id": 1, "operation": "Shutdown"}),
        ("bazarr_run_task", {"job": "update_bazarr"}),
        ("seerr_search", {"query": "bad\nquery"}),
    ],
)
async def test_invalid_no_io(all_tools, name, params):
    catalog, requests, _ = all_tools
    with pytest.raises(Problem, match="Invalid arguments"):
        await Gate(catalog).call(name, params)
    assert not requests
