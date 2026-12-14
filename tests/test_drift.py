"""Guard against stale releases and accidental retries of write probes."""

import subprocess
from pathlib import Path
from unittest.mock import Mock, call

import pytest


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from scripts import drift

    monkeypatch.setattr(drift, "docker", Mock())
    monkeypatch.setattr(drift.time, "sleep", Mock())
    return drift


def test_retry_lookup_and_pull_by_same_digest(runner, capsys):
    digest = "sha256:" + "a" * 64
    repo = "ghcr.io/linuxserver/plex"
    runner.docker.side_effect = [
        subprocess.CalledProcessError(
            1, ["docker", "buildx"], stderr="HTTP 503 private diagnostic"
        ),
        f"Digest:    {digest}\n",
        subprocess.TimeoutExpired(["docker", "pull"], 10),
        "ok",
    ]
    assert runner.resolve("plex") == repo + "@" + digest
    inspect = call("buildx", "imagetools", "inspect", repo + ":latest", timeout=45)
    pull = call("pull", repo + "@" + digest, timeout=240)
    assert runner.docker.call_args_list == [inspect, inspect, pull, pull]
    err = capsys.readouterr().err
    assert "503" in err and "private diagnostic" not in err and "timeout" in err


def test_cached_image_never_overrides_registry_failure(runner, tmp_path):
    (tmp_path / "seerr.tar").touch()
    (tmp_path / "seerr.digest").write_text("old")
    runner.docker.side_effect = subprocess.CalledProcessError(1, ["docker", "buildx"])
    with pytest.raises(subprocess.CalledProcessError):
        runner.check("seerr", "candidate", tmp_path)
    assert runner.docker.call_count == 3
    assert (tmp_path / "seerr.digest").read_text() == "old"
    assert all(
        c.args[-1] == "ghcr.io/seerr-team/seerr:latest" for c in runner.docker.call_args_list
    )


def test_invalid_manifest_fails_before_pull(runner):
    runner.docker.return_value = "Digest: sha256:short"
    with pytest.raises(RuntimeError, match="manifest"):
        runner.resolve("bazarr")
    assert runner.docker.call_count == 1


def test_probe_failure_cleans_up_without_replaying(runner, monkeypatch, capsys):
    monkeypatch.setattr(runner, "resolve", lambda name: "pinned")
    monkeypatch.setattr(runner, "credentials", lambda *a: "disposable-key")
    runner.docker.side_effect = [
        "network-id",
        "container-id",
        "",
        subprocess.CalledProcessError(
            1, ["docker", "run"], output="disposable-key", stderr="probe ended"
        ),
        "",
        "",
    ]
    with pytest.raises(RuntimeError, match="probe failed"):
        runner.check("sonarr", "candidate", None)
    assert runner.docker.call_args_list[-2:] == [
        call("rm", "-fv", "container-id"),
        call("network", "rm", "network-id"),
    ]
    assert runner.docker.call_count == 6
    assert "disposable-key" not in capsys.readouterr().err
