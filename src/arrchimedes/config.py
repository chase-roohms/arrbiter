"""Explicit capability selection. Never inherit an unrelated ambient credential."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

SERVICES = {
    "sonarr": "api/v3",
    "radarr": "api/v3",
    "prowlarr": "api/v1",
    "seerr": "api/v1",
    "tautulli": "api/v2",
    "plex": "",
    "bazarr": "api",
    "qbittorrent": "api/v2",
    "sabnzbd": "api",
}


@dataclass(frozen=True)
class Endpoint:
    url: str
    key: str = field(repr=False)
    user: str = ""
    password: str = field(default="", repr=False)


@dataclass(frozen=True)
class Settings:
    endpoints: dict[str, Endpoint]
    writes: frozenset[str]
    token: str = field(repr=False)
    approval: str = "operator"
    hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "[::1]")
    allowed: frozenset[str] = frozenset()
    timeout: int = 20
    ttl: int = 300
    socket: str = "/tmp/arrchimedes/operator.sock"
    inbox: Path | None = None


def load(env=None, *, http=True):
    env = os.environ if env is None else env

    def secret(name):
        file = env.get(name + "_FILE")
        value = env.get(name, "").strip()
        if file and value:
            raise ValueError(f"Set only one of {name} and {name}_FILE")
        if file:
            try:
                value = Path(file).read_text().strip()
            except OSError:
                raise ValueError(f"Cannot read {name}_FILE") from None
        if any(ord(c) < 32 for c in value):
            raise ValueError(f"Invalid {name}")
        return value

    def csv(name, default=""):
        return frozenset(x.strip().lower() for x in env.get(name, default).split(",") if x.strip())

    def number(name, default, low, high):
        value = env.get(name, str(default))
        if not value.isdecimal() or not low <= int(value) <= high:
            raise ValueError(f"{name} must be between {low} and {high}")
        return int(value)

    token = secret("ARRCHIMEDES_TOKEN")
    if http and (len(token) < 32 or not token.isascii() or any(c.isspace() for c in token)):
        raise ValueError("ARRCHIMEDES_TOKEN must be at least 32 non-space ASCII characters")
    endpoints = {}
    for name, api in SERVICES.items():
        prefix = name.upper()
        raw = env.get(prefix + "_URL", "").strip().rstrip("/")
        key = secret("PLEX_TOKEN" if name == "plex" else prefix + "_API_KEY")
        user = password = ""
        if name == "qbittorrent":
            user = env.get("QBITTORRENT_USERNAME", "").strip()
            password = secret("QBITTORRENT_PASSWORD")
            if key and (user or password):
                raise ValueError("Use either a qBittorrent API key or username/password")
        if not raw or not (key or (user and password)):
            continue
        try:
            url = urlsplit(raw)
            if url.port == 0:
                raise ValueError
        except ValueError:
            raise ValueError(f"Invalid {prefix}_URL host or port") from None
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or "\\" in raw
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in raw)
        ):
            raise ValueError(
                f"Invalid {prefix}_URL. Use an HTTP(S) base URL without credentials, query or fragment"
            )
        if token and token in (key, password):
            raise ValueError("Use a dedicated ARRCHIMEDES_TOKEN")
        endpoints[name] = Endpoint((raw + "/" + api).rstrip("/"), key, user, password)
    if not endpoints:
        raise ValueError("Configure at least one service URL and its credentials")
    writes = csv("ARRCHIMEDES_WRITES")
    if writes - endpoints.keys():
        raise ValueError("ARRCHIMEDES_WRITES must list only configured services")
    approval = env.get("ARRCHIMEDES_APPROVAL", "operator")
    if approval not in ("operator", "client", "host"):
        raise ValueError("ARRCHIMEDES_APPROVAL must be operator, client or host")
    hosts = csv("ARRCHIMEDES_HOSTS", "localhost,127.0.0.1,[::1]")
    if not hosts or "*" in "".join(hosts):
        raise ValueError("ARRCHIMEDES_HOSTS must contain explicit hostnames")
    inbox = None
    if env.get("SABNZBD_INBOX") and "sabnzbd" in endpoints:
        inbox = Path(env["SABNZBD_INBOX"])
        if (
            not inbox.is_absolute()
            or not inbox.is_dir()
            or inbox.is_symlink()
            or not os.access(inbox, os.R_OK | os.X_OK)
        ):
            raise ValueError("SABNZBD_INBOX must be an absolute, readable directory")
    return Settings(
        endpoints,
        writes,
        token,
        approval,
        tuple(sorted(hosts)),
        csv("ARRCHIMEDES_TOOLS"),
        number("ARRCHIMEDES_TIMEOUT", 20, 1, 120),
        number("ARRCHIMEDES_TTL", 300, 30, 900),
        env.get("ARRCHIMEDES_SOCKET", "/tmp/arrchimedes/operator.sock"),
        inbox,
    )
