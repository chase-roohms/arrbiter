"""Correlate selected read actions without expanding an operator's allowlist."""

import asyncio

from ..client import Problem
from ..tools import Text


def register(catalog):
    tool = catalog.group("stack")
    lookups = {
        "sonarr_library",
        "radarr_library",
        "plex_search",
        "seerr_search",
    } & catalog.actions.keys()
    queues = {
        "sonarr_queue",
        "radarr_queue",
        "qbittorrent_torrents",
        "sabnzbd_queue",
    } & catalog.actions.keys()

    checks = {
        "sonarr_health",
        "radarr_health",
        "prowlarr_health",
        "seerr_request_counts",
        "plex_libraries",
        "tautulli_status",
        "bazarr_status",
        "qbittorrent_transfer",
        "sabnzbd_info",
    } & catalog.actions.keys()

    async def fetch(names, params):
        async def one(key):
            action = catalog.actions[key]
            try:
                response = await action.invoke(**action.parse(params(key)))
                if key == "plex_libraries":
                    return {"sections": len(response)}
                if key == "sabnzbd_info":
                    return {"version": response["version"]}
                if isinstance(response, dict) and "items" in response:
                    response = {**response, "items": response["items"][:5]}
                return response
            except Problem as exc:
                return {"error": str(exc)}
            except Exception:
                return {"error": "Unexpected upstream response"}

        ordered = sorted(names)
        return dict(zip(ordered, await asyncio.gather(*(one(k) for k in ordered)), strict=True))

    if len(checks) >= 2:

        @tool(
            "status",
            "Check connected services in parallel. Returns version, health or counts for each allowed service and individual errors.",
        )
        async def status():
            return await fetch(checks, lambda _: {})

    if len(lookups) >= 2:

        @tool(
            "find",
            "Find a title across configured libraries, Plex and Seerr (may query TMDB). Returns up to five candidates per source. Match year and IDs before acting.",
        )
        async def find(query: Text):
            return await fetch(
                lookups,
                lambda k: {"query": query} if k == "seerr_search" else {"query": query, "limit": 5},
            )

    if len(queues) >= 2:

        @tool(
            "queues",
            "Compare import and download progress across connected managers and download clients. Returns five jobs per source.",
        )
        async def activity():
            return await fetch(queues, lambda _: {"limit": 5})
