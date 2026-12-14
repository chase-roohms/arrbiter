"""Servarr v3 (TV and movies) and v1 (indexers)."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import Field

from ..client import Problem
from ..tools import Id, Ids, Limit, Page, Text, page_of, pick


def quality(row):
    return ((row.get("quality") or {}).get("quality") or {}).get("name")


def summary(row):
    item = pick(
        row,
        "id title year tvdbId tmdbId imdbId status monitored nextAiring hasFile isAvailable sizeOnDisk inCinemas digitalRelease physicalRelease added qualityProfileId tags",
    )
    item.update(
        pick(
            row.get("statistics") or {},
            "seasonCount episodeCount episodeFileCount totalEpisodeCount sizeOnDisk",
        )
    )
    if row.get("movieFile"):
        item["quality"] = quality(row["movieFile"])
    return item


def episode(row):
    item = pick(
        row,
        "id seriesId seasonNumber episodeNumber title airDateUtc monitored hasFile episodeFileId",
    )
    if row.get("series"):
        item["seriesTitle"] = row["series"]["title"]
    return item


def activity(row):
    item = pick(
        row,
        "id status trackedDownloadStatus trackedDownloadState size sizeleft timeleft estimatedCompletionTime eventType date seriesId episodeId movieId indexerId successful downloadId",
    )
    item["quality"] = quality(row)
    for key in ("series", "movie"):
        if row.get(key):
            item[key] = row[key].get("title")
    if row.get("episode"):
        item["episode"] = episode(row["episode"])
    return item


def register(catalog, name):
    tool = catalog.group(name)
    c = catalog.clients[name]
    tv = name == "sonarr"
    index = name == "prowlarr"
    media = "series" if tv else "movie"
    domain = {"sonarr": "TV series", "radarr": "movies", "prowlarr": "indexers"}[name]
    joins = (
        {}
        if index
        else ({"includeSeries": True, "includeEpisode": True} if tv else {"includeMovie": True})
    )

    async def paged(route, page, limit, transform=activity, **params):
        data = await c.get(route, page=page, pageSize=limit, **params)
        return {
            "total": data["totalRecords"],
            "page": page,
            "items": [transform(r) for r in data["records"]],
        }

    @tool("health", f"Check {name.title()} version, health warnings and errors.")
    async def health():
        return {
            **pick(await c.get("system/status"), "version branch isDocker"),
            "alerts": [pick(r, "source type") for r in await c.get("health")],
        }

    @tool(
        "history", f"Recent history for {domain}, newest first. Includes local IDs and event types."
    )
    async def history(page: Page = 1, limit: Limit = 15):
        return await paged(
            "history", page, limit, sortKey="date", sortDirection="descending", **joins
        )

    @tool("tags", f"List {name.title()} tag IDs and labels.")
    async def tags():
        return [pick(x, "id label") for x in await c.get("tag")]

    @tool("create_tag", f"Create a {name.title()} tag and return its ID.", write=True)
    async def tag(label: Annotated[str, Field(pattern="^[a-z0-9-]{1,50}$")]):
        return pick(await c.post("tag", {"label": label}), "id label")

    @tool("delete_tag", f"Remove an unused {name.title()} tag by ID.", write=True, destructive=True)
    async def delete_tag(tag_id: Id):
        await c.request(f"tag/{tag_id}", method="DELETE")
        return {"deleted": tag_id}

    if index:
        register_prowlarr(tool, c)
        return

    @tool("queue", f"Check active downloads, remaining bytes and import status for {domain}.")
    async def queue(page: Page = 1, limit: Limit = 15):
        return await paged("queue", page, limit, **joins)

    @tool(
        "library",
        f"Search local {domain} by title or alternate name. Filter by monitoring or missing files. Returns local IDs.",
    )
    async def library(
        query: Text | None = None,
        monitored: bool | None = None,
        missing_only: bool = False,
        page: Page = 1,
        limit: Limit = 20,
    ):
        results = []
        for row in await c.get(media):
            if monitored is not None and row["monitored"] != monitored:
                continue
            titles = [row["title"], row.get("originalTitle") or ""]
            titles.extend(a.get("title") or "" for a in row.get("alternateTitles") or [])
            if query and not any(query.casefold() in t.casefold() for t in titles):
                continue
            stats = row.get("statistics") or {}
            if missing_only and (
                (tv and stats.get("episodeFileCount", 0) >= stats.get("episodeCount", 0))
                or (not tv and row["hasFile"])
            ):
                continue
            results.append(summary(row))
        return page_of(sorted(results, key=lambda x: x["title"].casefold()), page, limit)

    @tool(
        "details",
        f"Get one local {media} by ID including genres, tags, file or season information.",
    )
    async def details(item_id: Id):
        row = await c.get(f"{media}/{item_id}")
        result = {
            **summary(row),
            **pick(row, "genres overview runtime certification network studio"),
        }
        if tv:
            result["seasons"] = [pick(s, "seasonNumber monitored") for s in row.get("seasons", [])]
        return result

    @tool(
        "lookup",
        f"Find {domain} in the external metadata catalog before adding. Returns {'TVDB' if tv else 'TMDB'} IDs.",
    )
    async def lookup(query: Text, limit: Limit = 10):
        return [summary(r) for r in (await c.get(media + "/lookup", term=query))[:limit]]

    @tool("calendar", f"Get the {domain} release calendar. Start is YYYY-MM-DD, default today UTC.")
    async def calendar(
        start: str | None = None,
        days: Annotated[int, Field(ge=1, le=60)] = 7,
        page: Page = 1,
        limit: Limit = 20,
    ):
        try:
            first = date.fromisoformat(start) if start else datetime.now(UTC).date()
            end = first + timedelta(days=days)
        except (ValueError, OverflowError):
            raise Problem("Invalid calendar date") from None
        params = {"includeSeries": True} if tv else {}
        rows = await c.get("calendar", start=first.isoformat(), end=end.isoformat(), **params)
        return page_of([episode(r) if tv else summary(r) for r in rows], page, limit)

    @tool(
        "options",
        f"List configured root folder IDs, free bytes, quality profiles and disk space for {domain}.",
    )
    async def options():
        return {
            "roots": [pick(r, "id path freeSpace accessible") for r in await c.get("rootfolder")],
            "profiles": [pick(p, "id name upgradeAllowed") for p in await c.get("qualityprofile")],
        }

    @tool(
        "add",
        f"Add one {media} by {'TVDB' if tv else 'TMDB'} ID from lookup. Choose root and profile IDs from options. Optionally search now.",
        write=True,
    )
    async def add(
        external_id: Id,
        root_id: Id,
        quality_profile_id: Id,
        monitored: bool = True,
        search_now: bool = False,
    ):
        provider = "tvdb" if tv else "tmdb"
        matches = await c.get(media + "/lookup", term=f"{provider}:{external_id}")
        match = next((r for r in matches if r.get(provider + "Id") == external_id), None)
        root = next((r for r in await c.get("rootfolder") if r["id"] == root_id), None)
        if not match or not root or match.get("id"):
            raise Problem("Check the external ID, root ID and existing library membership")
        payload = pick(match, "title titleSlug year images tvdbId tmdbId seasons")
        payload.update(
            rootFolderPath=root["path"], qualityProfileId=quality_profile_id, monitored=monitored
        )
        if tv:
            payload.update(
                seasonFolder=True,
                addOptions={
                    "monitor": "all" if monitored else "none",
                    "searchForMissingEpisodes": search_now,
                },
            )
        else:
            payload.update(
                minimumAvailability="released", addOptions={"searchForMovie": search_now}
            )
        return summary(await c.post(media, payload))

    @tool(
        "edit", f"Change monitoring, quality profile or tags on a single local {media}.", write=True
    )
    async def edit(
        item_id: Id,
        monitored: bool | None = None,
        quality_profile_id: Id | None = None,
        tag_ids: Ids | None = None,
        tag_mode: Literal["add", "remove", "replace"] = "add",
    ):
        body = {media + "Ids": [item_id]}
        if monitored is not None:
            body["monitored"] = monitored
        if quality_profile_id:
            body["qualityProfileId"] = quality_profile_id
        if tag_ids:
            body.update(tags=tag_ids, applyTags=tag_mode)
        if len(body) == 1:
            raise Problem("Supply a change")
        await c.request(media + "/editor", method="PUT", body=body)
        return {"updated": item_id}

    @tool(
        "remove",
        f"Remove one local {media} from the database. Files are kept unless delete_files is explicitly true.",
        write=True,
        destructive=True,
    )
    async def remove(item_id: Id, delete_files: bool = False):
        await c.request(f"{media}/{item_id}", method="DELETE", params={"deleteFiles": delete_files})
        return {"removed": item_id, "delete_files": delete_files}

    @tool(
        "command",
        f"Start a refresh, disk rescan or release search for one local {media}. Searches may start downloads.",
        write=True,
    )
    async def command(item_id: Id, operation: Literal["refresh", "rescan", "search"]):
        commands = (
            {"refresh": "RefreshSeries", "rescan": "RescanSeries", "search": "SeriesSearch"}
            if tv
            else {"refresh": "RefreshMovie", "rescan": "RescanMovie", "search": "MoviesSearch"}
        )
        many = not tv and operation == "search"
        return pick(
            await c.post(
                "command",
                {
                    "name": commands[operation],
                    media + ("Ids" if many else "Id"): [item_id] if many else item_id,
                },
            ),
            "id name status",
        )

    @tool(
        "remove_queue",
        f"Remove a {name.title()} queue entry. Optionally remove from the download client or blocklist it. No automatic retry.",
        write=True,
        destructive=True,
    )
    async def remove_queue(queue_id: Id, remove_from_client: bool = False, blocklist: bool = False):
        await c.request(
            f"queue/{queue_id}",
            method="DELETE",
            params={
                "removeFromClient": remove_from_client,
                "blocklist": blocklist,
                "skipRedownload": True,
            },
        )
        return {"removed": queue_id}

    if tv:

        @tool(
            "episodes", "List episodes by local series ID. Filter by season and file availability."
        )
        async def episodes(
            series_id: Id,
            season: Annotated[int, Field(ge=0)] | None = None,
            missing_only: bool = False,
            page: Page = 1,
            limit: Limit = 20,
        ):
            rows = await c.get("episode", seriesId=series_id)
            return page_of(
                [
                    episode(r)
                    for r in rows
                    if (season is None or r["seasonNumber"] == season)
                    and (not missing_only or not r["hasFile"])
                ],
                page,
                limit,
            )

        @tool("missing", "List monitored, already aired TV episodes from Wanted Missing.")
        async def missing(page: Page = 1, limit: Limit = 20):
            return await paged(
                "wanted/missing",
                page,
                limit,
                episode,
                includeSeries=True,
                sortKey="airDateUtc",
                sortDirection="descending",
            )

        @tool(
            "monitor_episodes", "Set monitoring for selected local Sonarr episode IDs.", write=True
        )
        async def monitor(episode_ids: Ids, monitored: bool):
            await c.request(
                "episode/monitor",
                method="PUT",
                body={"episodeIds": episode_ids, "monitored": monitored},
            )
            return {"updated": episode_ids}

        @tool(
            "search_episodes",
            "Start automatic release searches for local Sonarr episode IDs. May download files.",
            write=True,
        )
        async def search_episodes(episode_ids: Ids):
            return pick(
                await c.post("command", {"name": "EpisodeSearch", "episodeIds": episode_ids}),
                "id status",
            )


def register_prowlarr(tool, c):
    @tool(
        "indexers",
        "List indexers with IDs, protocols, capabilities and priorities. Excludes connection details.",
    )
    async def indexers():
        return [
            pick(r, "id name enable protocol privacy priority supportsRss supportsSearch tags")
            for r in await c.get("indexer")
        ]

    @tool("status", "Inspect indexer backoff and failure times.")
    async def status():
        return [
            pick(r, "indexerId initialFailure mostRecentFailure disabledTill")
            for r in await c.get("indexerstatus")
        ]

    @tool("stats", "Report query performance and failure counts by indexer.")
    async def stats():
        data = await c.get("indexerstats")
        return [
            pick(
                r,
                "indexerId indexerName averageResponseTime numberOfQueries numberOfGrabs numberOfFailedQueries numberOfFailedGrabs",
            )
            for r in data["indexers"]
        ]

    @tool(
        "search",
        "Search configured indexers for a title. Returns metadata without tracker URLs or keys.",
    )
    async def search(query: Text, indexer_ids: Ids | None = None, limit: Limit = 15):
        rows = await c.get(
            "search", query=query, type="search", indexerIds=indexer_ids, limit=limit
        )
        return [
            pick(r, "indexerId indexer title size protocol seeders leechers age publishDate")
            for r in rows[:limit]
        ]

    @tool(
        "edit_indexer", "Enable, disable or change the priority of a specific indexer.", write=True
    )
    async def edit(
        indexer_id: Id,
        enabled: bool | None = None,
        priority: Annotated[int, Field(ge=1, le=50)] | None = None,
    ):
        if enabled is None and priority is None:
            raise Problem("Supply enabled or priority")
        body = {"ids": [indexer_id]}
        if enabled is not None:
            body["enable"] = enabled
        if priority:
            body["priority"] = priority
        await c.request("indexer/bulk", method="PUT", body=body)
        return {"updated": indexer_id}

    @tool(
        "sync",
        "Synchronize indexers to connected apps or test all configured indexers.",
        write=True,
    )
    async def sync(operation: Literal["sync", "test"]):
        return pick(
            await c.post(
                "command",
                {"name": "ApplicationIndexerSync" if operation == "sync" else "TestAllIndexers"},
            ),
            "id name status",
        )
