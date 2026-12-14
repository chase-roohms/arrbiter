import httpx2
import pytest

from arrchimedes.config import SERVICES, load
from arrchimedes.services import build


def env_for(*names):
    env = {"ARRCHIMEDES_TOKEN": "a" * 35}
    for name in names:
        env[name.upper() + "_URL"] = f"https://{name}.invalid/prefix/"
        env["PLEX_TOKEN" if name == "plex" else name.upper() + "_API_KEY"] = name + "-key"
    return env


@pytest.fixture
def env():
    return env_for(*SERVICES)


@pytest.fixture
async def all_tools(env, tmp_path):
    (tmp_path / "example.nzb").write_bytes(b"sample")
    env["SABNZBD_INBOX"] = str(tmp_path)
    requests = []
    responses = []

    def upstream(request):
        requests.append(request)
        return responses.pop(0)

    env["ARRCHIMEDES_WRITES"] = ",".join(SERVICES)
    catalog = build(load(env), httpx2.MockTransport(upstream))
    yield catalog, requests, responses
    await catalog.close()
