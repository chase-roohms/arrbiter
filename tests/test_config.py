import pytest
from conftest import env_for

from arrchimedes.approval import Gate
from arrchimedes.config import SERVICES, load
from arrchimedes.server import definitions
from arrchimedes.services import build


@pytest.mark.parametrize("service", SERVICES)
async def test_activation(service):
    env = env_for(service)
    single = build(load(env))
    assert all(k.startswith(service + "_") for k in single.actions)
    assert all(t.annotations.read_only_hint for t in definitions(Gate(single)))
    assert not any(x.write for x in single.actions.values())
    await single.close()
    env["ARRCHIMEDES_WRITES"] = service
    writable = build(load(env))
    assert any(x.write for x in writable.actions.values())
    assert all(x.tool.annotations.read_only_hint is not x.write for x in writable.actions.values())
    await writable.close()
    del env["ARRCHIMEDES_WRITES"]
    del env["PLEX_TOKEN" if service == "plex" else service.upper() + "_API_KEY"]
    with pytest.raises(ValueError, match="at least one"):
        load(env)


@pytest.mark.parametrize(
    "key,value",
    [
        ("ARRCHIMEDES_TOKEN", "tiny"),
        ("ARRCHIMEDES_TOKEN", " " * 40),
        ("ARRCHIMEDES_TOKEN", "☃" * 33),
        ("SONARR_URL", "not-a-url"),
        ("SONARR_URL", "http://localhost:bogus"),
        ("SONARR_URL", "http://localhost:0"),
        ("SONARR_URL", "http://localhost:70000"),
        ("SONARR_URL", "https://example.org/\x00"),
        ("SONARR_URL", "file:///etc/passwd"),
        ("SONARR_URL", "https://user:pass@example.org"),
        ("SONARR_URL", "http://x/?token=secret"),
        ("SONARR_API_KEY", "x\nb"),
        ("SONARR_API_KEY_FILE", "any"),
        ("SONARR_API_KEY", "a" * 35),
        ("ARRCHIMEDES_TIMEOUT", "0"),
        ("ARRCHIMEDES_TTL", "NaN"),
        ("ARRCHIMEDES_HOSTS", "*"),
        ("ARRCHIMEDES_WRITES", "all"),
        ("ARRCHIMEDES_WRITES", "radarr"),
        ("ARRCHIMEDES_APPROVAL", "off"),
    ],
)
def test_bad_config(key, value):
    with pytest.raises(ValueError):
        load({**env_for("sonarr"), key: value})


def test_secrets(tmp_path):
    secret = tmp_path / "key"
    env = {"SONARR_URL": "https://svc.internal", "SONARR_API_KEY_FILE": str(secret)}
    with pytest.raises(ValueError, match="Cannot read"):
        load(env, http=False)
    secret.write_text("my-secret\n")
    settings = load(env, http=False)
    assert settings.endpoints["sonarr"].key == "my-secret"
    assert "my-secret" not in repr(settings)
    with pytest.raises(ValueError):
        load({**env_for("qbittorrent"), "QBITTORRENT_USERNAME": "user"})


async def test_allowlist_and_incomplete():
    env = {
        **env_for("sonarr", "radarr"),
        "SEERR_URL": "http://seerr",
        "PLEX_TOKEN": "abc",
        "ARRCHIMEDES_TOOLS": "sonarr_tags, radarr_queue",
    }
    settings = load(env)
    assert set(settings.endpoints) == {"sonarr", "radarr"}
    catalog = build(settings)
    assert set(catalog.actions) == {"sonarr_tags", "radarr_queue"}
    await catalog.close()
    with pytest.raises(ValueError, match="available tools"):
        build(load({**env, "ARRCHIMEDES_TOOLS": "sonarr_add"}))
