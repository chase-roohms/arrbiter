import argparse
import asyncio
import json
import logging
import os
import socket
import sys

import uvicorn

from .approval import Gate
from .config import load
from .server import definitions, http_app, stdio
from .services import build


def operator(command, rid):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(370)
        client.connect(os.getenv("ARRCHIMEDES_SOCKET", "/tmp/arrchimedes/operator.sock"))
        client.sendall(f"{command} {rid}\n".encode())
        result = json.loads(client.makefile("rb").readline())
        print(json.dumps(result, indent=2, ensure_ascii=True))
        if "error" in result:
            raise SystemExit(1)


def main():
    parser = argparse.ArgumentParser(prog="arrchimedes")
    parser.add_argument(
        "command",
        nargs="?",
        default="serve",
        choices=["serve", "stdio", "tools", "pending", "approve", "reject", "show"],
    )
    parser.add_argument("request_id", nargs="?")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("httpcore2").setLevel(logging.WARNING)
    if args.command in {"pending", "approve", "reject", "show"}:
        rid = args.request_id or "-"
        if args.command != "pending" and (
            len(rid) != 32 or any(c not in "0123456789abcdef" for c in rid)
        ):
            parser.error("Expected a 32-character request ID")
        try:
            if args.command == "approve":
                operator("show", rid)
                if input("Type approve to submit this change: ") != "approve":
                    sys.exit("Not approved")
            operator(args.command, rid)
        except (OSError, ValueError):
            sys.exit("Operator socket unavailable. Check mode and run inside the server container.")
        return
    try:
        settings = load(http=args.command == "serve")
        if args.command == "serve":
            uvicorn.run(
                http_app(settings),
                host=args.host,
                port=args.port,
                access_log=False,
                proxy_headers=False,
                limit_concurrency=100,
            )
        elif args.command == "stdio":
            asyncio.run(stdio(settings))
        else:
            catalog = build(settings)
            for tool in definitions(Gate(catalog)):
                print(tool.name, "read" if tool.annotations.read_only_hint else "write")
            asyncio.run(catalog.close())
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
