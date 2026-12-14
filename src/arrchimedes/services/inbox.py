"""Optional SABnzbd imports from an operator-mounted, read-only NZB directory."""

import asyncio
import hashlib
import os
import re
import stat
from pathlib import Path
from typing import Annotated

from pydantic import Field

from ..client import Problem
from ..tools import Page, pick

MAX_BYTES = 16 * 1024 * 1024
NAME = r"^[^./\\\x00-\x1f][^/\\\x00-\x1f]{0,240}\.[nN][zZ][bB]$"
Filename = Annotated[str, Field(pattern=NAME)]
SHA256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def read_nzb(directory: Path, filename: str) -> bytes:
    if not re.fullmatch(NAME, filename):
        raise Problem("Invalid NZB name")
    try:
        with os.fdopen(
            os.open(directory / filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
        ) as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BYTES:
                raise Problem("Expected a regular NZB file of at most 16 MiB")
            data = f.read(MAX_BYTES + 1)
            if len(data) != info.st_size:
                raise Problem("NZB changed during inspection")
            return data
    except OSError:
        raise Problem("Cannot read NZB from the configured inbox") from None


def listing(directory, page, limit):
    names = sorted(
        f.name
        for f in directory.iterdir()
        if re.fullmatch(NAME, f.name) and not f.is_symlink() and f.is_file()
    )
    items = []
    for filename in names[(page - 1) * limit : page * limit]:
        try:
            data = read_nzb(directory, filename)
            items.append(
                {
                    "filename": filename,
                    "bytes": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                }
            )
        except Problem as exc:
            items.append({"filename": filename, "error": str(exc)})
    return {"page": page, "total": len(names), "items": items}


def register(catalog):
    client = catalog.clients["sabnzbd"]
    tool = catalog.group("sabnzbd")
    directory = catalog.settings.inbox

    @tool(
        "inbox",
        "List operator-provided NZB filenames, sizes and SHA-256 values in the mounted inbox.",
    )
    async def inbox(page: Page = 1, limit: Annotated[int, Field(ge=1, le=10)] = 5):
        return await asyncio.to_thread(listing, directory, page, limit)

    @tool(
        "add",
        "Submit one mounted NZB by filename and SHA-256 from sabnzbd_inbox. Starts paused by default. Keeps the original file.",
        write=True,
    )
    async def add(
        filename: Filename,
        sha256: SHA256,
        paused: bool = True,
        category: Annotated[str, Field(pattern="^[a-zA-Z0-9 _-]{1,80}$")] | None = None,
    ):
        data = await asyncio.to_thread(read_nzb, directory, filename)
        if hashlib.sha256(data).hexdigest() != sha256:
            raise Problem(
                "NZB content changed. Check the inbox again before proposing a new import."
            )
        response = await client.request(
            method="POST",
            params={"mode": "addfile", "priority": -2 if paused else 0, "cat": category},
            files={"nzbfile": (filename, data, "application/x-nzb")},
        )
        if not response.get("nzo_ids"):
            raise Problem("SABnzbd returned no job ID. Inspect the queue before trying again.")
        return pick(response, "status nzo_ids")
