"""Use the host's policy or stage short-lived proposals for explicit approval."""

import asyncio
import json
import os
import secrets
import stat
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from .client import Problem


@dataclass(frozen=True)
class Proposal:
    tool: str
    payload: str
    expires: float


class Gate:
    def __init__(self, catalog):
        self.catalog = catalog
        self.pending = {}
        self.completed = {}
        self.policy = catalog.settings.approval
        self.ttl = catalog.settings.ttl
        self.enabled = any(a.write for a in catalog.actions.values())

    def expire(self):
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v.expires > now}
        self.completed = {k: v for k, v in self.completed.items() if v[0] > now}

    def stage(self, name, args):
        self.expire()
        if len(self.pending) >= 100:
            raise Problem("Too many pending writes")
        payload = json.dumps(args, sort_keys=True)
        for rid, p in self.pending.items():
            if p.tool == name and p.payload == payload:
                return self.preview(rid)
        rid = secrets.token_hex(16)
        self.pending[rid] = Proposal(name, payload, time.monotonic() + self.ttl)
        return self.preview(rid)

    def preview(self, rid):
        self.expire()
        if rid not in self.pending:
            raise Problem("Unknown, expired or consumed request")
        p = self.pending[rid]
        return {
            "state": "pending",
            "request_id": rid,
            "tool": p.tool,
            "arguments": json.loads(p.payload),
            "expires_in_seconds": round(p.expires - time.monotonic()),
            "approval": self.policy,
            "next": f"Operator: run arrchimedes approve {rid} inside the container"
            if self.policy == "operator"
            else "Show the entire proposal and obtain explicit user approval before calling arrchimedes_confirm.",
        }

    async def decide(self, rid, approve):
        preview = self.preview(rid)
        # Consume before the first await. A network failure must never cause automatic replay.
        del self.pending[rid]

        def record(state):
            if len(self.completed) >= 500:
                del self.completed[next(iter(self.completed))]
            self.completed[rid] = (time.monotonic() + self.ttl, state)
            return {"state": state, "request_id": rid}

        if not approve:
            return record("rejected")
        action = self.catalog.actions[preview["tool"]]
        record("outcome unknown")
        result = await self.catalog.execute(action, preview["arguments"])
        return {**record("submitted"), "result": result}

    async def call(self, name, inputs):
        if self.enabled and name in self.controls():
            rid = inputs.get("request_id")
            if set(inputs) != {"request_id"} or not isinstance(rid, str):
                raise Problem("Supply only request_id")
            self.expire()
            if name == "arrchimedes_status":
                if rid in self.completed:
                    return {"request_id": rid, "state": self.completed[rid][1]}
                return self.preview(rid)
            return await self.decide(rid, name == "arrchimedes_confirm")
        action = self.catalog.actions.get(name)
        if not action:
            raise Problem("Tool unavailable")
        args = action.parse(inputs)
        if action.write and self.policy != "host":
            return self.stage(name, args)
        return await self.catalog.execute(action, args)

    def controls(self):
        if not self.enabled or self.policy == "host":
            return {}
        ops = {"arrchimedes_status": "Inspect a proposed write or check its outcome."}
        if self.policy == "client":
            ops.update(
                arrchimedes_confirm="Execute a proposal only after the user confirms the exact arguments.",
                arrchimedes_cancel="Discard a pending proposal.",
            )
        return ops

    async def operator(self, reader, writer):
        try:
            async with asyncio.timeout(5):
                op, rid = (await reader.readline()).decode().strip().split()
            if op == "show":
                result = self.preview(rid)
            elif op in ("approve", "reject"):
                result = await self.decide(rid, op == "approve")
            elif op == "pending":
                self.expire()
                result = [self.preview(key) for key in list(self.pending)]
            else:
                raise Problem("Unknown command")
        except Problem as exc:
            result = {"error": str(exc)}
        except Exception:
            result = {"error": "Operator request failed"}
        writer.write(json.dumps(result).encode() + b"\n")
        await writer.drain()
        writer.close()

    @asynccontextmanager
    async def listen(self):
        if not self.enabled or self.policy != "operator":
            yield
            return
        path = Path(self.catalog.settings.socket)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = path.parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Operator socket needs a private directory owned by this process")
        server = await asyncio.start_unix_server(self.operator, path=path)
        await asyncio.to_thread(path.chmod, 0o600)
        try:
            async with server:
                yield
        finally:
            await asyncio.to_thread(path.unlink, missing_ok=True)
