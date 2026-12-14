"""Runs inside the candidate image on a disposable fixture's private loopback."""

import asyncio
import json
import sys
from pathlib import Path

from arrchimedes.approval import Gate
from arrchimedes.config import load
from arrchimedes.services import build


def setup(name, env):
    if name == "sabnzbd":
        inbox = Path("/tmp/inbox")
        inbox.mkdir()
        (inbox / "fixture.nzb").write_text("""<?xml version="1.0" encoding="UTF-8"?>
<nzb xmlns="http://www.newzbin.com/DTD/2003/nzb">
<file poster="fixture@example.invalid" date="1600000000" subject="fixture.txt (1/1)">
<groups><group>alt.test</group></groups>
<segments><segment bytes="123456" number="1">sample@example.invalid</segment></segments>
</file></nzb>""")
        env["SABNZBD_INBOX"] = str(inbox)


async def check_host_approval(env):
    """Exercise a direct write and its cleanup against a disposable Sonarr."""
    settings = load(
        {**env, "ARRCHIMEDES_WRITES": "sonarr", "ARRCHIMEDES_APPROVAL": "host"}, http=False
    )
    catalog = build(settings)
    try:
        gate = Gate(catalog)
        assert not gate.controls()
        tag = await gate.call("sonarr_create_tag", {"label": "arrchimedes-host"})
        assert tag["label"] == "arrchimedes-host" and tag in await gate.call("sonarr_tags", {})
        await gate.call("sonarr_delete_tag", {"tag_id": tag["id"]})
        assert tag not in await gate.call("sonarr_tags", {})
        print("sonarr host write and cleanup verified", flush=True)
    finally:
        await catalog.close()


async def probe(name, env):
    setup(name, env)
    catalog = build(
        load({**env, "ARRCHIMEDES_WRITES": name, "ARRCHIMEDES_TIMEOUT": "65"}, http=False)
    )
    gate = Gate(catalog)

    async def call(action, **params):
        print(name, action, flush=True)
        tool = f"{name}_{action}"
        result = await gate.call(tool, params)
        if catalog.actions[tool].write:
            assert result["state"] == "pending"
            result = (await gate.decide(result["request_id"], True))["result"]
        return result

    try:
        if name in ("sonarr", "radarr", "prowlarr"):
            assert (await call("health"))["version"]
            assert "items" in await call("history")
            if name == "prowlarr":
                for action in ("indexers", "stats", "status"):
                    assert isinstance(await call(action), list)
            else:
                for action in ("library", "calendar", "queue"):
                    assert "items" in await call(action)
                assert (await call("options"))["profiles"]
                if name == "sonarr":
                    assert "total" in await call("missing")
            tag = await call("create_tag", label="arrchimedes-test")
            assert tag["label"] == "arrchimedes-test" and tag in await call("tags")
            await call("delete_tag", tag_id=tag["id"])
            assert tag not in await call("tags")
            if name == "sonarr":
                await check_host_approval(env)
        elif name == "seerr":
            assert (await call("request_counts"))["total"] == 1
            assert (await call("requests", titles=False))["items"][0]["tmdbId"] == 123
            assert (await call("request_status", request_id=1, titles=False))["status"] == "pending"
            assert (await call("issues"))["items"][0]["status"] == 1
            await call("set_issue", issue_id=1, status="resolved")
            assert (await call("issues"))["items"][0]["status"] == 2
            await call("set_issue", issue_id=1, status="open")
            assert (await call("issues"))["items"][0]["status"] == 1
            await call("manage_request", request_id=1, operation="delete")
            assert (await call("request_counts"))["total"] == 0
        elif name == "tautulli":
            assert (await call("status"))["version"]
            assert "sessions" in await call("activity")
            assert "items" in await call("history")
            for action in ("libraries", "users", "recent", "stats"):
                assert isinstance(await call(action), list)
            await call("delete_history", row_ids=[1])
        elif name == "plex":
            c = catalog.clients[name]
            await c.request(
                "library/sections",
                method="POST",
                params={
                    "name": "Sample",
                    "type": "movie",
                    "agent": "tv.plex.agents.movie",
                    "scanner": "Plex Movie",
                    "language": "en-US",
                    "location": "/tmp",
                },
                text=True,
            )
            sections = await call("libraries")
            key = int(sections[0]["key"])
            assert "items" in await call("browse", section_id=key)
            assert "items" in await call("recent")
            assert isinstance(await call("search", query="sample"), list)
            assert isinstance(await call("sessions"), list)
            assert isinstance(await call("playlists"), list)
            await call("scan", section_id=key)
        elif name == "bazarr":
            assert (await call("status"))["bazarr_version"]
            for kind in ("series", "movie"):
                assert "items" in await call("library", kind=kind)
            for kind in ("episodes", "movies"):
                for action in ("wanted", "history"):
                    assert "items" in await call(action, kind=kind)
            assert isinstance(await call("profiles"), list)
            assert any(t["job_id"] == "check_health" for t in await call("tasks"))
            await call("run_task", job="check_health")
        elif name == "qbittorrent":
            assert (await call("transfer"))["version"]
            assert isinstance(await call("torrents"), list)
            await call("manage_tag", operation="create", tag="fixture")
            assert "fixture" in (await call("labels"))["tags"]
            # Synthetic hash, no tracker, stopped on a network without Internet access.
            hash_id = "b1" * 20
            await call("add", info_hash=hash_id)
            for _ in range(20):
                rows = await call("torrents")
                if rows:
                    break
                await asyncio.sleep(0.25)
            assert rows[0]["hash"] == hash_id and rows[0]["state"].startswith(("stopped", "paused"))
            await call("label", torrent_hash=hash_id, operation="addTags", label="fixture")
            assert "fixture" in (await call("torrents"))[0]["tags"]
            await call("control", torrent_hash=hash_id, operation="stop")
            await call("speed", direction="download", bytes_per_second=102400)
            assert (await call("transfer"))["dl_rate_limit"] == 102400
            await call("delete", torrent_hash=hash_id)
            assert not await call("torrents")
            await call("manage_tag", operation="delete", tag="fixture")
            assert "fixture" not in (await call("labels"))["tags"]
        elif name == "sabnzbd":
            assert (await call("info"))["version"]
            assert "items" in await call("history")
            await call("speed", percent=90)
            entry = (await call("inbox"))["items"][0]
            result = await call("add", filename=entry["filename"], sha256=entry["sha256"])
            job = result["nzo_ids"][0]
            rows = (await call("queue"))["items"]
            assert rows[0]["nzo_id"] == job and rows[0]["status"].lower() == "paused"
            await call("job", job_id=job, operation="top")
            await call("job", job_id=job, operation="delete")
            assert not (await call("queue"))["items"]
            for op in ("pause", "resume"):
                await call("pause", operation=op)
                assert (await call("queue"))["paused"] == (op == "pause")
        else:
            raise ValueError("Unexpected fixture")
    finally:
        await catalog.close()


if __name__ == "__main__":
    asyncio.run(probe(*json.loads(sys.stdin.readline())))
