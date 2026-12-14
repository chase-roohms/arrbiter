"""Generate strict schemas from handlers and register only selected capabilities."""

import asyncio
import inspect
import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from mcp.types import Tool, ToolAnnotations
from pydantic import ConfigDict, Field, ValidationError, create_model

from .client import Client, Problem

Id = Annotated[int, Field(gt=0, le=2147483647)]
Page = Annotated[int, Field(ge=1, le=10000)]
Limit = Annotated[int, Field(ge=1, le=50)]
Text = Annotated[str, Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]+$")]
Ids = Annotated[list[Id], Field(min_length=1, max_length=50)]


def pick(obj, keys):
    return {k: obj[k] for k in keys.split() if obj.get(k) is not None}


def page_of(rows, page, limit):
    return {"total": len(rows), "page": page, "items": rows[(page - 1) * limit : page * limit]}


def clean(value, secrets):
    if isinstance(value, dict):
        return {k: clean(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [clean(v, secrets) for v in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret and secret in value:
                value = value.replace(secret, "[redacted]")
        return re.sub(r"(?i)(?:https?://|magnet:\?)[^\s]+", "[link]", value)[:800]
    return value


@dataclass
class Action:
    tool: Tool
    model: type
    invoke: Callable
    write: bool

    def parse(self, inputs):
        try:
            return self.model.model_validate(inputs).model_dump(mode="json")
        except ValidationError as exc:
            fields = ", ".join(
                str(e["loc"][0])
                for e in exc.errors()
                if e["loc"] and e["loc"][0] in self.model.model_fields
            )
            raise Problem("Invalid arguments" + (": " + fields if fields else "")) from None


class Catalog:
    def __init__(self, settings, transport=None):
        self.settings = settings
        self.actions = {}
        self.clients = {
            k: Client(k, v, settings.timeout, transport) for k, v in settings.endpoints.items()
        }
        self.secrets = [settings.token] + [
            s for c in self.clients.values() for s in (c.endpoint.key, c.endpoint.password)
        ]
        self.slots = asyncio.Semaphore(12)

    def group(self, name):
        def register(label, description, *, write=False, destructive=False):
            def add(handler):
                key = f"{name}_{label}"
                if write and name not in self.settings.writes:
                    return handler
                if self.settings.allowed and key not in self.settings.allowed:
                    return handler
                if key in self.actions:
                    raise ValueError("Duplicate tool " + key)
                params = inspect.signature(handler).parameters
                fields = {
                    k: (
                        p.annotation,
                        p.default if p.default is not inspect.Parameter.empty else ...,
                    )
                    for k, p in params.items()
                }
                model = create_model(
                    key, __config__=ConfigDict(extra="forbid", strict=True), **fields
                )
                effect = ""
                if write:
                    effect = (
                        " Executes immediately when called."
                        if self.settings.approval == "host"
                        else " Stages a change for approval."
                    )
                tool = Tool(
                    name=key,
                    description=description + effect,
                    input_schema=model.model_json_schema(),
                    annotations=ToolAnnotations(
                        read_only_hint=not write,
                        destructive_hint=destructive,
                        idempotent_hint=not write,
                        open_world_hint=True,
                    ),
                )
                self.actions[key] = Action(tool, model, handler, write)
                return handler

            return add

        return register

    async def execute(self, action, params):
        try:
            async with self.slots, asyncio.timeout(self.settings.timeout * 3):
                value = await action.invoke(**params)
            result = clean(value, self.secrets)
            if len(json.dumps(result)) > 160000:
                raise Problem("Result too large. Narrow the query or reduce the page size.")
            return result
        except Problem:
            raise
        except Exception as exc:
            logging.warning("Failure in %s (%s)", action.tool.name, type(exc).__name__)
            raise Problem(f"{action.tool.name}: upstream error or unexpected response") from None

    async def close(self):
        for c in self.clients.values():
            await c.http.aclose()
