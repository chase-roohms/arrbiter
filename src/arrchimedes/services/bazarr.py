"""Bazarr movie, series and subtitle tools."""

from typing import Literal

from ..tools import Id, Limit, Page, pick

Kind = Literal["movie", "series"]
Item = Literal["movies", "episodes"]


def register(catalog):
    c = catalog.clients["bazarr"]
    tool = catalog.group("bazarr")

    async def listing(path, page, limit, **filters):
        obj = await c.get(path, start=(page - 1) * limit, length=limit, **filters)
        return {
            "total": obj.get("total"),
            "items": [
                pick(
                    row,
                    "title seriesTitle sonarrSeriesId sonarrEpisodeId radarrId episode_number season episode profileId missing_subtitles missingSubtitles monitored year language timestamp action",
                )
                for row in obj["data"]
            ],
        }

    @tool("status", "Get Bazarr, Sonarr and Radarr versions as seen by Bazarr.")
    async def status():
        return pick(
            (await c.get("system/status"))["data"], "bazarr_version sonarr_version radarr_version"
        )

    @tool(
        "library",
        "Browse Bazarr TV or movie subtitle coverage. Optionally filter by Sonarr series or Radarr movie ID.",
    )
    async def library(kind: Kind, item_id: Id | None = None, page: Page = 1, limit: Limit = 15):
        movies = kind == "movie"
        filters = {"radarrid[]" if movies else "seriesid[]": item_id}
        return await listing("movies" if movies else "series", page, limit, **filters)

    @tool("wanted", "List episodes or movies with missing subtitles.")
    async def wanted(kind: Item, page: Page = 1, limit: Limit = 15):
        return await listing(kind + "/wanted", page, limit)

    @tool("history", "Review recent subtitle actions for episodes or movies.")
    async def history(kind: Item, page: Page = 1, limit: Limit = 15):
        return await listing(kind + "/history", page, limit)

    @tool("profiles", "List configured subtitle language profile IDs and names.")
    async def profiles():
        return [
            pick(row, "profileId name cutoff") for row in await c.get("system/languages/profiles")
        ]

    @tool(
        "subtitles",
        "Scan disk, sync metadata or find and download missing subtitles for one Sonarr series or Radarr movie ID.",
        write=True,
    )
    async def action(
        kind: Kind, item_id: Id, operation: Literal["scan-disk", "sync", "search-missing"]
    ):
        movies = kind == "movie"
        await c.request(
            "movies" if movies else "series",
            method="PATCH",
            form={"action": operation, "radarrid" if movies else "seriesid": item_id},
        )
        return {"action": operation, "id": item_id}

    @tool(
        "set_profile",
        "Assign a subtitle language profile to a Sonarr series or Radarr movie ID.",
        write=True,
    )
    async def assign(kind: Kind, item_id: Id, profile_id: Id):
        movies = kind == "movie"
        await c.request(
            "movies" if movies else "series",
            method="POST",
            form={"profileid": profile_id, "radarrid" if movies else "seriesid": item_id},
        )
        return {"id": item_id, "profile_id": profile_id}

    @tool("tasks", "List scheduled Bazarr jobs and next run times.")
    async def tasks():
        return [
            pick(r, "job_id name job_running next_run_time")
            for r in (await c.get("system/tasks"))["data"]
        ]

    @tool(
        "run_task",
        "Trigger a Bazarr health check, cache maintenance or subtitle inventory scan.",
        write=True,
    )
    async def task(
        job: Literal[
            "check_health",
            "cache_cleanup",
            "series_full_scan_subtitles",
            "movies_full_scan_subtitles",
        ],
    ):
        await c.request("system/tasks", method="POST", form={"taskid": job})
        return {"requested": job}
