"""Seerr requests, issues and availability. Keep requester details private."""

import asyncio
from typing import Annotated, Literal

from pydantic import Field

from ..client import Problem
from ..tools import Id, Limit, Page, Text, pick

Media = Literal["tv", "movie"]
Seasons = Annotated[list[Annotated[int, Field(ge=0, le=9999)]], Field(min_length=1, max_length=100)]
REQUEST = {1: "pending", 2: "approved", 3: "declined", 4: "failed", 5: "completed"}
STATUS = {
    1: "unknown",
    2: "pending",
    3: "processing",
    4: "partially available",
    5: "available",
    6: "blocklisted",
    7: "deleted",
}


def availability(media):
    return {
        "availability": STATUS.get(media.get("status"), "unknown"),
        "availability4k": STATUS.get(media.get("status4k"), "unknown"),
    }


def title(row):
    result = pick(row, "mediaType title name releaseDate firstAirDate")
    result["tmdbId"] = row["id"]
    result.update(availability(row.get("mediaInfo") or {}))
    return result


def register(catalog):
    c = catalog.clients["seerr"]
    tool = catalog.group("seerr")

    async def request_info(row, resolve):
        item = pick(row, "id type is4k createdAt updatedAt")
        item["status"] = REQUEST.get(row["status"], "unknown")
        item["seasons"] = [s["seasonNumber"] for s in row.get("seasons") or []]
        media = row.get("media") or {}
        item.update(pick(media, "tmdbId tvdbId"))
        item.update(availability(media))
        if resolve and row["type"] in ("movie", "tv") and media.get("tmdbId"):
            try:
                details = await c.get(f"{row['type']}/{int(media['tmdbId'])}")
                item["title"] = details.get("title") or details.get("name")
            except Problem:
                item["title"] = None
        return item

    @tool("request_counts", "Summarize Seerr requests by type, approval and availability.")
    async def counts():
        return pick(
            await c.get("request/count"),
            "total movie tv pending approved declined processing available completed",
        )

    @tool(
        "requests",
        "List recent Seerr requests and fulfillment. Disable titles to skip external metadata lookups.",
    )
    async def requests(
        status: Literal[
            "all",
            "pending",
            "approved",
            "available",
            "processing",
            "unavailable",
            "failed",
            "deleted",
            "completed",
        ] = "all",
        page: Page = 1,
        limit: Annotated[int, Field(ge=1, le=10)] = 5,
        titles: bool = True,
    ):
        data = await c.get(
            "request", filter=status, sort="added", take=limit, skip=(page - 1) * limit
        )
        rows = await asyncio.gather(*(request_info(r, titles) for r in data["results"]))
        return {"total": data["pageInfo"]["results"], "page": page, "items": rows}

    @tool("request_status", "Inspect one Seerr request ID, its seasons and availability.")
    async def request_status(request_id: Id, titles: bool = True):
        return await request_info(await c.get(f"request/{request_id}"), titles)

    @tool(
        "search",
        "Search Seerr for movie and TV titles via TMDB. Returns TMDB IDs and availability.",
    )
    async def search(query: Text, page: Annotated[int, Field(ge=1, le=500)] = 1):
        data = await c.get("search", query=query, page=page)
        return {
            "page": page,
            "totalPages": data["totalPages"],
            "items": [title(r) for r in data["results"] if r["mediaType"] in ("movie", "tv")],
        }

    @tool(
        "details",
        "Inspect a movie or show by TMDB ID. Includes season counts, Seerr media ID and existing request IDs.",
    )
    async def details(media_type: Media, tmdb_id: Id):
        row = await c.get(f"{media_type}/{tmdb_id}")
        media = row.get("mediaInfo") or {}
        return {
            **title(row),
            **pick(row, "numberOfSeasons numberOfEpisodes overview runtime"),
            "mediaId": media.get("id"),
            "requests": [r["id"] for r in media.get("requests") or []],
        }

    @tool("issues", "List reported Seerr playback and media issues by ID, without user identities.")
    async def issues(
        status: Literal["all", "open", "resolved"] = "all", page: Page = 1, limit: Limit = 10
    ):
        data = await c.get("issue", filter=status, take=limit, skip=(page - 1) * limit)
        return {
            "total": data["pageInfo"]["results"],
            "items": [
                {
                    **pick(r, "id issueType status createdAt problemSeason problemEpisode"),
                    **pick(r.get("media") or {}, "tmdbId mediaType"),
                }
                for r in data["results"]
            ],
        }

    @tool(
        "request",
        "Request a title by TMDB ID. For TV supply season numbers or all. Auto-approval may start a download.",
        write=True,
    )
    async def request(
        media_type: Media,
        tmdb_id: Id,
        seasons: Seasons | Literal["all"] | None = None,
        is_4k: bool = False,
        server_id: Annotated[int, Field(ge=0)] | None = None,
        profile_id: Id | None = None,
    ):
        if (media_type == "tv") != (seasons is not None):
            raise Problem("Supply seasons for TV only")
        payload = {
            "mediaType": media_type,
            "mediaId": tmdb_id,
            "seasons": seasons,
            "is4k": is_4k,
            "serverId": server_id,
            "profileId": profile_id,
        }
        return await request_info(
            await c.post("request", {k: v for k, v in payload.items() if v is not None}), False
        )

    @tool(
        "manage_request",
        "Approve, decline, retry or delete one existing request by request ID. Approval or retry may start downloads.",
        write=True,
        destructive=True,
    )
    async def manage(request_id: Id, operation: Literal["approve", "decline", "retry", "delete"]):
        if operation == "delete":
            await c.request(f"request/{request_id}", method="DELETE")
        else:
            await c.post(f"request/{request_id}/{operation}", {})
        return {"request_id": request_id, "action": operation}

    @tool(
        "report_issue",
        "Report a problem using a Seerr media ID, not a TMDB ID. The message is visible to server users.",
        write=True,
    )
    async def report(
        media_id: Id, issue_type: Literal["video", "audio", "subtitle", "other"], message: Text
    ):
        code = {"video": 1, "audio": 2, "subtitle": 3, "other": 4}[issue_type]
        return pick(
            await c.post("issue", {"mediaId": media_id, "issueType": code, "message": message}),
            "id status",
        )

    @tool("set_issue", "Resolve or reopen an existing Seerr issue.", write=True)
    async def set_issue(issue_id: Id, status: Literal["open", "resolved"]):
        await c.post(f"issue/{issue_id}/{status}", {})
        return {"issue_id": issue_id, "status": status}
