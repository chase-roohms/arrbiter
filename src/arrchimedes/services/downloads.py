"""Download queues with explicit single-job controls."""

from typing import Annotated, Literal

from pydantic import Field

from ..client import Problem
from ..tools import Limit, Page, Text, page_of, pick

Hash = Annotated[str, Field(pattern="^[0-9a-fA-F]{40}$")]
# Current queues use UUIDs. Older installations keep SABnzbd_nzo_* IDs.
Job = Annotated[
    str,
    Field(
        pattern="^(SABnzbd_nzo_[a-zA-Z0-9_-]{1,100}|[a-fA-F0-9]{8}(-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})$"
    ),
]
Label = Annotated[str, Field(pattern="^[a-zA-Z0-9 _-]{1,80}$")]
Speed = Annotated[int, Field(ge=0, le=2147483647)]


def qbittorrent(catalog):
    c = catalog.clients["qbittorrent"]
    tool = catalog.group("qbittorrent")

    async def post(path, **data):
        out = await c.request(path, method="POST", form=data, text=True)
        if out and out.lower().startswith(("fail", "error")):
            raise Problem("qBittorrent rejected the operation")
        return {"accepted": True}

    @tool(
        "transfer",
        "Get qBittorrent version, connection status, total bytes and current transfer rates.",
    )
    async def transfer():
        return {
            "version": await c.request("app/version", text=True),
            **pick(
                await c.get("transfer/info"),
                "connection_status dl_info_speed up_info_speed dl_info_data up_info_data dl_rate_limit up_rate_limit",
            ),
        }

    @tool(
        "torrents",
        "List torrents by status and optional category. Returns hashes for per-job actions.",
    )
    async def torrents(
        state: Literal[
            "all",
            "downloading",
            "seeding",
            "completed",
            "stopped",
            "active",
            "inactive",
            "stalled",
            "errored",
        ] = "all",
        category: Text | None = None,
        page: Page = 1,
        limit: Limit = 15,
    ):
        rows = await c.get(
            "torrents/info",
            filter=state,
            category=category,
            sort="added_on",
            reverse=True,
            offset=(page - 1) * limit,
            limit=limit,
        )
        return [
            pick(
                r,
                "name hash size progress state category tags dlspeed upspeed ratio eta amount_left added_on",
            )
            for r in rows
        ]

    @tool("files", "Inspect file names and progress for one torrent by 40-character hash.")
    async def files(torrent_hash: Hash, page: Page = 1, limit: Limit = 20):
        return page_of(
            [
                pick(r, "index name size progress priority")
                for r in await c.get("torrents/files", hash=torrent_hash)
            ],
            page,
            limit,
        )

    @tool("labels", "List qBittorrent categories and tags without filesystem locations.")
    async def labels():
        return {
            "categories": sorted(await c.get("torrents/categories")),
            "tags": await c.get("torrents/tags"),
        }

    @tool(
        "control",
        "Start, stop, recheck or reannounce one torrent by hash (qBittorrent 5+).",
        write=True,
    )
    async def control(
        torrent_hash: Hash, operation: Literal["start", "stop", "recheck", "reannounce"]
    ):
        return await post("torrents/" + operation, hashes=torrent_hash)

    @tool(
        "add",
        "Add a BitTorrent v1 info hash using a tracker-free magnet. Defaults to stopped.",
        write=True,
    )
    async def add(info_hash: Hash, stopped: bool = True, category: Label | None = None):
        return await post(
            "torrents/add",
            urls="magnet:?xt=urn:btih:" + info_hash,
            stopped=str(stopped).lower(),
            category=category or "",
        )

    @tool(
        "delete",
        "Remove one torrent. Its data is kept unless delete_files is explicitly true.",
        write=True,
        destructive=True,
    )
    async def delete(torrent_hash: Hash, delete_files: bool = False):
        return await post(
            "torrents/delete", hashes=torrent_hash, deleteFiles=str(delete_files).lower()
        )

    @tool("label", "Change one torrent's category or add/remove a tag.", write=True)
    async def label(
        torrent_hash: Hash, operation: Literal["setCategory", "addTags", "removeTags"], label: Label
    ):
        return await post(
            "torrents/" + operation,
            hashes=torrent_hash,
            **{"category" if operation == "setCategory" else "tags": label},
        )

    @tool(
        "manage_tag",
        "Create or remove one qBittorrent tag. Removal unlabels torrents.",
        write=True,
        destructive=True,
    )
    async def tags(tag: Label, operation: Literal["create", "delete"]):
        return await post(f"torrents/{operation}Tags", tags=tag)

    @tool(
        "speed",
        "Set the global upload or download limit in bytes per second. Zero removes the limit.",
        write=True,
    )
    async def speed(direction: Literal["upload", "download"], bytes_per_second: Speed):
        return await post("transfer/set" + direction.capitalize() + "Limit", limit=bytes_per_second)


def sabnzbd(catalog):
    c = catalog.clients["sabnzbd"]
    tool = catalog.group("sabnzbd")

    async def change(mode, **params):
        result = await c.request(method="POST", params={"mode": mode, **params})
        return pick(result, "status nzo_ids result")

    @tool("queue", "Read SABnzbd queue, global pause, speed and remaining time.")
    async def queue(page: Page = 1, limit: Limit = 15):
        q = (await c.get(mode="queue", start=(page - 1) * limit, limit=limit))["queue"]
        return {
            **pick(q, "paused speed timeleft mbleft noofslots status speedlimit"),
            "items": [
                pick(r, "nzo_id filename status percentage mb mbleft cat timeleft priority")
                for r in q["slots"]
            ],
        }

    @tool("history", "List completed, failed and retried SABnzbd jobs.")
    async def history(page: Page = 1, limit: Limit = 15):
        q = (await c.get(mode="history", start=(page - 1) * limit, limit=limit))["history"]
        return {
            "total": q["noofslots"],
            "items": [
                pick(r, "nzo_id name category bytes status completed download_time")
                for r in q["slots"]
            ],
        }

    @tool("info", "Get SABnzbd version and available download categories.")
    async def info():
        return {
            "version": (await c.get(mode="version"))["version"],
            "categories": (await c.get(mode="get_cats"))["categories"],
        }

    @tool("pause", "Pause or resume SABnzbd globally or for a single queue ID.", write=True)
    async def pause(operation: Literal["pause", "resume"], job_id: Job | None = None):
        return (
            await change("queue", name=operation, value=job_id)
            if job_id
            else await change(operation)
        )

    @tool(
        "job",
        "Retry a failed history job, send a queued job to the front or remove it without deleting files.",
        write=True,
        destructive=True,
    )
    async def job(job_id: Job, operation: Literal["retry", "top", "delete"]):
        if operation == "retry":
            return await change("retry", value=job_id)
        if operation == "top":
            return await change("switch", value=job_id, value2=0)
        return await change("queue", name="delete", value=job_id, del_files=0)

    @tool("category", "Change a queued SABnzbd job's category.", write=True)
    async def category(job_id: Job, category: Label):
        return await change("change_cat", value=job_id, value2=category)

    @tool(
        "speed",
        "Set SABnzbd's speed limit as a percentage of configured maximum, 1 to 100.",
        write=True,
    )
    async def speed(percent: Annotated[int, Field(ge=1, le=100)]):
        return await change("config", name="speedlimit", value=f"{percent}%")
