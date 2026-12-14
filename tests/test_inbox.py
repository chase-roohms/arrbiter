import hashlib

import httpx2
import pytest
from conftest import env_for

from arrchimedes.approval import Gate
from arrchimedes.client import Problem
from arrchimedes.config import load
from arrchimedes.services import build
from arrchimedes.services.inbox import MAX_BYTES, listing, read_nzb


def test_inbox_path_required(tmp_path):
    for value in ["relative", str(tmp_path / "missing")]:
        with pytest.raises(ValueError, match="SABNZBD_INBOX"):
            load({**env_for("sabnzbd"), "SABNZBD_INBOX": value})


async def test_import_opt_in(tmp_path):
    for settings, expected in [
        ({"ARRCHIMEDES_WRITES": "sabnzbd"}, set()),
        ({"SABNZBD_INBOX": str(tmp_path)}, {"sabnzbd_inbox"}),
    ]:
        catalog = build(load({**env_for("sabnzbd"), **settings}))
        assert {"sabnzbd_add", "sabnzbd_inbox"} & catalog.actions.keys() == expected
        await catalog.close()


def test_inbox_boundaries(tmp_path):
    actual = tmp_path / "example.nzb"
    actual.write_bytes(b"fixture")
    (tmp_path / "secret.txt").write_bytes(b"ignored")
    (tmp_path / "link.nzb").symlink_to(actual)
    (tmp_path / "empty.nzb").touch()
    with (tmp_path / "large.nzb").open("wb") as f:
        f.truncate(MAX_BYTES + 1)
    result = listing(tmp_path, 1, 5)
    assert result["total"] == 3
    assert sum("error" in entry for entry in result["items"]) == 2
    for name in (
        "../example.nzb",
        "link.nzb",
        "secret.txt",
        ".hidden.nzb",
        "large.nzb",
        "empty.nzb",
        "missing.nzb",
    ):
        with pytest.raises(Problem):
            read_nzb(tmp_path, name)


async def test_file_change_requires_new_review(all_tools, tmp_path):
    catalog, requests, _ = all_tools
    gate = Gate(catalog)
    entry = (await gate.call("sabnzbd_inbox", {}))["items"][0]
    proposal = await gate.call(
        "sabnzbd_add", {"filename": entry["filename"], "sha256": entry["sha256"]}
    )
    (tmp_path / entry["filename"]).write_bytes(b"different")
    with pytest.raises(Problem, match="changed"):
        await gate.decide(proposal["request_id"], True)
    assert not requests


async def test_missing_job_id(all_tools):
    catalog, requests, responses = all_tools
    gate = Gate(catalog)
    proposal = await gate.call(
        "sabnzbd_add", {"filename": "example.nzb", "sha256": hashlib.sha256(b"sample").hexdigest()}
    )
    responses.append(httpx2.Response(200, json={"status": True}))
    with pytest.raises(Problem, match="no job ID"):
        await gate.decide(proposal["request_id"], True)
    assert len(requests) == 1
