"""Runs inside the candidate image on a disposable fixture's private loopback."""

import asyncio
import json
import sys

from arrbiter.approval import Gate
from arrbiter.config import load
from arrbiter.services import build


async def probe(name, env):
    catalog = build(load({**env, "ARRBITER_WRITES": name, "ARRBITER_TIMEOUT": "65"}, http=False))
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
            tag = await call("create_tag", label="arrbiter-test")
            assert tag["label"] == "arrbiter-test" and tag in await call("tags")
            await call("delete_tag", tag_id=tag["id"])
            assert tag not in await call("tags")
        elif name == "seerr":
            assert (await call("request_counts"))["total"] == 1
            assert (await call("requests", titles=False))["items"][0]["tmdbId"] == 123
            assert (await call("request_status", request_id=1, titles=False))["status"] == "pending"
            assert (await call("issues"))["items"][0]["status"] == 1
            await call("set_issue", issue_id=1, status="resolved")
            assert (await call("issues"))["items"][0]["status"] == 2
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
            await call("manage_tag", operation="delete", tag="fixture")
            assert "fixture" not in (await call("labels"))["tags"]
        elif name == "sabnzbd":
            assert (await call("info"))["version"]
            assert "items" in await call("history")
            for op in ("pause", "resume"):
                await call("pause", operation=op)
                assert (await call("queue"))["paused"] == (op == "pause")
        else:
            raise ValueError("Unexpected fixture")
    finally:
        await catalog.close()


if __name__ == "__main__":
    asyncio.run(probe(*json.loads(sys.stdin.readline())))
