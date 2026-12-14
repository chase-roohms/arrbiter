import httpx2
import pytest

from arrchimedes.client import Client, Problem
from arrchimedes.config import Endpoint
from arrchimedes.tools import clean


@pytest.mark.parametrize("cookie", ["SID", "QBT_SID_8080"])
async def test_login(cookie):
    requests = []

    def handler(request):
        requests.append(request)
        if request.url.path.endswith("/login"):
            assert request.headers["origin"] == "https://qb.invalid"
            assert b"password=pass" in request.content
            return httpx2.Response(204, headers={"Set-Cookie": f"{cookie}=abcd; HttpOnly; Path=/"})
        assert request.headers["cookie"] == cookie + "=abcd"
        return httpx2.Response(403 if len(requests) == 3 else 200, json=[])

    c = Client(
        "qbittorrent",
        Endpoint("https://qb.invalid/api/v2", "", "admin", "pass"),
        transport=httpx2.MockTransport(handler),
    )
    assert await c.get("torrents/info") == []
    with pytest.raises(Problem, match="403"):
        await c.get("torrents/info")
    assert len(requests) == 3
    assert await c.get("torrents/info") == []
    assert len(requests) == 5
    await c.http.aclose()


@pytest.mark.parametrize(
    ("status", "content", "service", "message"),
    [
        (200, b"bad", "radarr", "format"),
        (200, b'{"response":{"result":"error"}}', "tautulli", "command failed"),
        (200, b'{"status":false}', "sabnzbd", "failed"),
        (302, b"", "sonarr", "HTTP 302"),
        (200, b"Fails.", "qbittorrent", "login failed"),
        (0, b"", "sonarr", "timed out"),
    ],
)
async def test_failures(status, content, service, message):
    def handler(request):
        if status == 0:
            raise httpx2.ReadTimeout("private detail")
        return httpx2.Response(
            status, content=content, headers={"Location": "http://unexpected.invalid"}
        )

    c = Client(
        service,
        Endpoint("https://svc.invalid", "", "admin", "password"),
        transport=httpx2.MockTransport(handler),
    )
    with pytest.raises(Problem, match=message):
        await c.get("example")
    await c.http.aclose()


@pytest.mark.parametrize("path", ["../", "/", "path?token=bad", "other#fragment", "\\"])
async def test_no_dynamic_routes(all_tools, path):
    cat, requests, _ = all_tools
    with pytest.raises(Problem, match="Invalid route"):
        await cat.clients["sonarr"].get(path)
    assert not requests


async def test_output_limits(all_tools):
    cat, _, responses = all_tools
    responses.append(httpx2.Response(200, json=[{"label": "x" * 900}] * 220))
    with pytest.raises(Problem, match="too large"):
        await cat.execute(cat.actions["sonarr_tags"], {})
    responses.append(httpx2.Response(200, json=[1]))
    with pytest.raises(Problem, match="unexpected"):
        await cat.execute(cat.actions["sonarr_tags"], {})
    assert clean({"a": ["s3cret https://invalid.example/?token=test"]}, ["s3cret"]) == {
        "a": ["[redacted] [link]"]
    }
