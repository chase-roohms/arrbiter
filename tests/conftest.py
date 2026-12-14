import httpx2
import pytest

from arrbiter.config import SERVICES, load
from arrbiter.services import build


def env_for(*names):
    env = {"ARRBITER_TOKEN": "a" * 35}
    for name in names:
        env[name.upper() + "_URL"] = f"https://{name}.invalid/prefix/"
        env["PLEX_TOKEN" if name == "plex" else name.upper() + "_API_KEY"] = name + "-key"
    return env


@pytest.fixture
def env():
    return env_for(*SERVICES)


@pytest.fixture
async def all_tools(env):
    requests = []
    responses = []

    def upstream(request):
        requests.append(request)
        return responses.pop(0)

    env["ARRBITER_WRITES"] = ",".join(SERVICES)
    catalog = build(load(env), httpx2.MockTransport(upstream))
    yield catalog, requests, responses
    await catalog.close()
