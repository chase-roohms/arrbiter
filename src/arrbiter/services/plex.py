"""Plex Media Server and Tautulli. Project individual safe fields."""

from typing import Annotated, Literal

from pydantic import Field

from ..client import Problem
from ..tools import Id, Ids, Limit, Page, Text, pick


def metadata(row):
    return pick(
        row,
        "ratingKey title type year parentTitle grandparentTitle index parentIndex duration viewCount viewOffset addedAt lastViewedAt userRating librarySectionID",
    )


def plex(catalog):
    c = catalog.clients["plex"]
    tool = catalog.group("plex")

    async def listing(path, page, limit):
        data = await c.get(
            path, **{"X-Plex-Container-Start": (page - 1) * limit, "X-Plex-Container-Size": limit}
        )
        return {
            "total": data.get("totalSize", data["size"]),
            "items": [metadata(r) for r in data.get("Metadata", [])[:limit]],
        }

    @tool("libraries", "List Plex library sections, IDs and last scan times.")
    async def libraries():
        return [
            pick(d, "key title type updatedAt scannedAt")
            for d in (await c.get("library/sections")).get("Directory", [])
        ]

    @tool("browse", "Browse Plex section content by section ID, returning rating keys.")
    async def browse(section_id: Id, page: Page = 1, limit: Limit = 20):
        return await listing(f"library/sections/{section_id}/all", page, limit)

    @tool("recent", "List recently added Plex media.")
    async def recent(page: Page = 1, limit: Limit = 15):
        return await listing("library/recentlyAdded", page, limit)

    @tool("search", "Search Plex library hubs for titles, shows and episodes.")
    async def search(query: Text, limit: Limit = 15):
        data = await c.get("hubs/search", query=query, limit=limit)
        return [metadata(r) for hub in data.get("Hub", []) for r in hub.get("Metadata", [])][:limit]

    @tool("item", "Read Plex metadata and playback state by rating key.")
    async def item(rating_key: Id):
        row = (await c.get(f"library/metadata/{rating_key}"))["Metadata"][0]
        return {**metadata(row), **pick(row, "summary contentRating studio originallyAvailableAt")}

    @tool(
        "sessions", "See active Plex titles, playback position and stream mode without client IPs."
    )
    async def sessions():
        data = await c.get("status/sessions")
        return [
            {
                **metadata(r),
                "state": (r.get("Player") or {}).get("state"),
                "decision": (r.get("TranscodeSession") or {}).get("videoDecision"),
            }
            for r in data.get("Metadata", [])
        ]

    @tool("playlists", "List Plex playlists and item counts.")
    async def playlists():
        return [
            pick(r, "ratingKey title playlistType leafCount smart")
            for r in (await c.get("playlists")).get("Metadata", [])
        ]

    @tool("scan", "Request a scan of one Plex library section.", write=True)
    async def scan(section_id: Id):
        await c.request(f"library/sections/{section_id}/refresh", text=True)
        return {"submitted": section_id}

    @tool(
        "watched",
        "Mark a Plex item watched or unwatched for the configured Plex account.",
        write=True,
    )
    async def watched(rating_key: Id, watched: bool):
        await c.request(
            ":/scrobble" if watched else ":/unscrobble",
            params={"key": rating_key, "identifier": "com.plexapp.plugins.library"},
            text=True,
        )
        return {"watched": watched, "ratingKey": rating_key}

    @tool("rate", "Rate a Plex item from 0 to 10 for the configured account.", write=True)
    async def rate(rating_key: Id, rating: Annotated[int, Field(ge=0, le=10)]):
        await c.request(
            ":/rate",
            method="PUT",
            params={
                "key": rating_key,
                "identifier": "com.plexapp.plugins.library",
                "rating": rating,
            },
            text=True,
        )
        return {"rating": rating, "ratingKey": rating_key}

    @tool(
        "create_playlist",
        "Create a local video or audio playlist from Plex rating keys.",
        write=True,
    )
    async def create_playlist(
        title: Text, rating_keys: Ids, kind: Literal["video", "audio"] = "video"
    ):
        machine = (await c.get("identity"))["machineIdentifier"]
        uri = f"server://{machine}/com.plexapp.plugins.library/library/metadata/" + ",".join(
            map(str, rating_keys)
        )
        obj = await c.request(
            "playlists",
            method="POST",
            params={"type": kind, "title": title, "smart": 0, "uri": uri},
        )
        return [metadata(r) for r in obj.get("Metadata", [])]

    @tool(
        "delete_playlist",
        "Delete a playlist by rating key. Media files are retained.",
        write=True,
        destructive=True,
    )
    async def delete(playlist_id: Id):
        await c.request(f"playlists/{playlist_id}", method="DELETE", text=True)
        return {"deleted": playlist_id}


def tautulli(catalog):
    c = catalog.clients["tautulli"]
    tool = catalog.group("tautulli")
    fields = "row_id session_key rating_key title full_title year media_type grandparent_title parent_title user_id friendly_name platform player state percent_complete progress_percent transcode_decision video_resolution duration date started stopped plays total_plays total_duration"

    @tool("status", "Check Tautulli version and Plex connectivity.")
    async def status():
        info = await c.get(cmd="get_tautulli_info")
        server = await c.get(cmd="server_status")
        return {"version": info["tautulli_version"], "connected": server.get("connected", False)}

    @tool("activity", "Inspect Plex streams, playback progress and transcoding through Tautulli.")
    async def activity():
        obj = await c.get(cmd="get_activity")
        return {
            **pick(obj, "stream_count total_bandwidth stream_count_transcode"),
            "sessions": [pick(r, fields) for r in obj.get("sessions", [])],
        }

    @tool(
        "history",
        "Read Plex watch history. Optionally filter by Tautulli user ID or Plex rating key.",
    )
    async def history(
        user_id: Id | None = None, rating_key: Id | None = None, page: Page = 1, limit: Limit = 15
    ):
        data = await c.get(
            cmd="get_history",
            user_id=user_id,
            rating_key=rating_key,
            start=(page - 1) * limit,
            length=limit,
        )
        return {"total": data["recordsFiltered"], "items": [pick(r, fields) for r in data["data"]]}

    @tool("libraries", "List Tautulli library IDs, names and media counts.")
    async def libraries():
        return [
            pick(r, "section_id section_name section_type count parent_count child_count")
            for r in await c.get(cmd="get_libraries")
        ]

    @tool(
        "users", "List Tautulli user IDs and display names. Excludes emails, tokens and addresses."
    )
    async def users():
        return [pick(r, "user_id friendly_name is_active") for r in await c.get(cmd="get_users")]

    @tool("recent", "Show recent additions across Plex libraries using Tautulli.")
    async def recent(limit: Limit = 10):
        return [
            pick(r, fields)
            for r in (await c.get(cmd="get_recently_added", count=limit))["recently_added"]
        ]

    @tool(
        "stats", "Top movies, TV, users or platforms by play count or watch time over a date range."
    )
    async def stats(
        group: Literal["top_movies", "top_tv", "top_users", "top_platforms"] = "top_movies",
        days: Annotated[int, Field(ge=1, le=3650)] = 30,
        metric: Literal["plays", "duration"] = "plays",
        limit: Limit = 10,
    ):
        data = await c.get(
            cmd="get_home_stats",
            stat_id=group,
            stats_type=metric,
            time_range=days,
            stats_count=limit,
        )
        if isinstance(data, dict):
            data = [data]
        return [pick(row, fields) for stat in data for row in stat.get("rows", [])][:limit]

    @tool("refresh", "Refresh Tautulli's inventory of Plex libraries or users.", write=True)
    async def refresh(target: Literal["libraries", "users"]):
        await c.get(cmd=f"refresh_{target}_list")
        return {"requested": target}

    @tool(
        "terminate",
        "Stop one active Plex stream using its Tautulli session key. The viewer will be disconnected.",
        write=True,
        destructive=True,
    )
    async def terminate(session_key: Id, message: Text = "Stream ended by server operator"):
        result = await c.get(cmd="terminate_session", session_key=session_key, message=message)
        if isinstance(result, dict) and result.get("result") == "error":
            raise Problem("Stream termination failed")
        return {"requested": session_key}

    @tool(
        "delete_history",
        "Remove specific Tautulli history rows. Does not remove media files.",
        write=True,
        destructive=True,
    )
    async def remove(row_ids: Ids):
        await c.get(cmd="delete_history", row_ids=",".join(map(str, row_ids)))
        return {"requested": row_ids}
