"""MCP over authenticated Streamable HTTP or a local stdio pipe."""

import hmac
import json
from contextlib import asynccontextmanager

from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from .approval import Gate
from .client import Problem
from .services import build


def definitions(gate):
    tools = [action.tool for action in gate.catalog.actions.values()]
    for name, desc in gate.controls().items():
        tools.append(
            types.Tool(
                name=name,
                description=desc,
                inputSchema={
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"request_id": {"type": "string", "pattern": "^[0-9a-f]{32}$"}},
                    "required": ["request_id"],
                },
                annotations=types.ToolAnnotations(
                    readOnlyHint=name == "arrbiter_status",
                    destructiveHint=name == "arrbiter_confirm",
                    openWorldHint=name == "arrbiter_confirm",
                ),
            )
        )
    return sorted(tools, key=lambda t: t.name)


def protocol(gate):
    server = Server("arrbiter")

    @server.list_tools()
    async def tools():
        return definitions(gate)

    @server.call_tool(validate_input=False)
    async def call(name, arguments):
        try:
            result = await gate.call(name, arguments)
            return [
                types.TextContent(
                    type="text", text=json.dumps(result, separators=(",", ":"), allow_nan=False)
                )
            ]
        except Problem:
            raise
        except Exception:
            raise Problem("Unexpected tool error") from None

    return server


def http_app(settings, transport=None):
    if len(settings.token) < 32:
        raise ValueError("HTTP requires a strong token")
    catalog = build(settings, transport)
    gate = Gate(catalog)
    allowed = list(settings.hosts) + [h + ":*" for h in settings.hosts]
    manager = StreamableHTTPSessionManager(
        app=protocol(gate),
        stateless=True,
        json_response=True,
        max_request_body_size=65536,
        security_settings=TransportSecuritySettings(allowed_hosts=allowed, allowed_origins=[]),
    )

    @asynccontextmanager
    async def lifespan(app):
        try:
            async with gate.listen(), manager.run():
                yield
        finally:
            await catalog.close()

    class Endpoint:
        async def __call__(self, scope, receive, send):
            headers = Headers(scope=scope)
            auth = headers.getlist("authorization")
            if len(auth) != 1 or not hmac.compare_digest(
                auth[0].encode(), b"Bearer " + settings.token.encode()
            ):
                await PlainTextResponse(
                    "Unauthorized", 401, headers={"WWW-Authenticate": 'Bearer realm="arrbiter"'}
                )(scope, receive, send)
                return
            if headers.getlist("origin") or len(headers.getlist("host")) != 1:
                await PlainTextResponse("Invalid origin or host", 403)(scope, receive, send)
                return
            await manager.handle_request(scope, receive, send)

    async def health(request):
        return PlainTextResponse("ok")

    app = Starlette(
        lifespan=lifespan, routes=[Route("/healthz", health), Route("/mcp", Endpoint())]
    )
    app.router.redirect_slashes = False
    return app


async def stdio(settings):
    catalog = build(settings)
    gate = Gate(catalog)
    server = protocol(gate)
    try:
        async with gate.listen(), stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    finally:
        await catalog.close()
