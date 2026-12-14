"""Start the packaged server in an isolated container and check the HTTP boundary."""

import json
import secrets
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

image = sys.argv[1]
token = secrets.token_hex(32)
name = "arrchimedes-smoke-" + secrets.token_hex(6)
http = build_opener(ProxyHandler({}))


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def rpc(url, method, params, auth):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = Request(
        url + "/mcp",
        data=body,
        headers={
            "Authorization": "Bearer " + auth,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        },
    )
    with http.open(req, timeout=5) as response:
        return json.load(response)["result"]


container = docker(
    "run",
    "--name",
    name,
    "--read-only",
    "--tmpfs",
    "/tmp:mode=1777,noexec,nosuid,size=16m",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "-d",
    "-p",
    "127.0.0.1::8000",
    "-e",
    "ARRCHIMEDES_TOKEN=" + token,
    "-e",
    "SONARR_URL=http://fixture.invalid",
    "-e",
    "SONARR_API_KEY=sample",
    "-e",
    "ARRCHIMEDES_WRITES=sonarr",
    image,
)
try:
    url = "http://" + docker("port", container, "8000/tcp")
    for _ in range(60):
        try:
            with http.open(url + "/healthz", timeout=2) as page:
                assert page.read() == b"ok"
            break
        except OSError:
            time.sleep(0.5)
    else:
        raise RuntimeError("Container did not become ready")
    try:
        rpc(url, "tools/list", {}, "incorrect")
        raise RuntimeError("Anonymous access accepted")
    except HTTPError as exc:
        assert exc.code == 401
    assert (
        rpc(
            url,
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "smoke", "version": "1"},
            },
            token,
        )["serverInfo"]["name"]
        == "arrchimedes"
    )
    names = {t["name"] for t in rpc(url, "tools/list", {}, token)["tools"]}
    assert {"sonarr_library", "sonarr_create_tag", "arrchimedes_status"} <= names
    assert "arrchimedes_confirm" not in names and "plex_libraries" not in names
    proposal = rpc(
        url, "tools/call", {"name": "sonarr_create_tag", "arguments": {"label": "test"}}, token
    )
    rid = json.loads(proposal["content"][0]["text"])["request_id"]
    assert (
        json.loads(docker("exec", container, "arrchimedes", "reject", rid))["state"] == "rejected"
    )
    assert docker("exec", container, "id", "-u") == "10001"
    print("Container, authentication, MCP discovery, proposal and operator rejection passed.")
finally:
    docker("rm", "-fv", container)
