"""Fixed-origin HTTP adapters. Never include upstream bodies or URLs in errors."""

import asyncio
import json
from urllib.parse import urlsplit

import httpx2

from .config import Endpoint


class Problem(Exception):
    """An error safe to return to an MCP client."""


class Client:
    def __init__(self, name: str, endpoint: Endpoint, timeout=20, transport=None):
        self.name = name
        self.endpoint = endpoint
        self.lock = asyncio.Lock()
        headers = {"Accept": "application/json"}
        if name == "plex":
            headers.update(
                {
                    "X-Plex-Token": endpoint.key,
                    "X-Plex-Client-Identifier": "arrchimedes",
                    "X-Plex-Product": "Arrchimedes",
                    "X-Plex-Version": "1",
                }
            )
        elif name == "qbittorrent":
            parsed = urlsplit(endpoint.url)
            headers["Origin"] = f"{parsed.scheme}://{parsed.netloc}"
            if endpoint.key:
                headers["Authorization"] = "Bearer " + endpoint.key
        elif name != "sabnzbd":
            headers["X-Api-Key"] = endpoint.key
        self.http = httpx2.AsyncClient(
            headers=headers,
            trust_env=False,
            follow_redirects=False,
            timeout=timeout,
            limits=httpx2.Limits(max_connections=8),
            transport=transport,
        )

    def _session(self):
        return any(name == "SID" or name.startswith("QBT_SID_") for name in self.http.cookies)

    async def _login(self):
        async with self.lock:
            if not self._session():
                r = await self.http.post(
                    self.endpoint.url + "/auth/login",
                    data={"username": self.endpoint.user, "password": self.endpoint.password},
                )
                if not r.is_success or not self._session():
                    raise Problem("qbittorrent: login failed")

    async def request(
        self, path="", *, method="GET", params=None, body=None, form=None, files=None, text=False
    ):
        # All paths are constants or validated integer/enum segments.
        if any(c in path for c in ("..", "?", "#", "\\")) or path.startswith("/"):
            raise Problem("Invalid route")
        url = self.endpoint.url + ("/" + path if path else "")
        params = {k: v for k, v in (params or {}).items() if v is not None}
        if self.name == "sabnzbd":
            params.update(apikey=self.endpoint.key, output="json")
        login = self.name == "qbittorrent" and not self.endpoint.key
        try:
            if login:
                await self._login()
            async with self.http.stream(
                method, url, params=params, json=body, data=form, files=files
            ) as r:
                if login and r.status_code == 403:
                    self.http.cookies.clear()
                if not r.is_success:
                    raise Problem(f"{self.name}: HTTP {r.status_code}")
                raw = bytearray()
                async for part in r.aiter_bytes():
                    raw.extend(part)
                    if len(raw) > 64 * 1024 * 1024:
                        raise Problem(f"{self.name}: response exceeds 64 MiB")
            if not raw:
                return {}
            if text:
                return raw.decode().strip()
            obj = json.loads(raw)
        except httpx2.TimeoutException:
            raise Problem(f"{self.name}: timed out") from None
        except (httpx2.HTTPError, UnicodeError, ValueError):
            raise Problem(f"{self.name}: connection or response format error") from None
        if self.name == "tautulli":
            env = obj["response"]
            if env.get("result") != "success":
                raise Problem("tautulli: command failed")
            return env.get("data")
        if self.name == "sabnzbd" and (obj.get("error") or obj.get("status") is False):
            raise Problem("sabnzbd: operation failed")
        if self.name == "plex":
            return obj.get("MediaContainer", obj)
        return obj

    async def get(self, path="", **params):
        return await self.request(path, params=params)

    async def post(self, path, body):
        return await self.request(path, method="POST", body=body)
