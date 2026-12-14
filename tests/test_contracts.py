"""Independent expectations for every public action, including upstream verbs and paths."""

import hashlib
import json
from urllib.parse import parse_qs

import httpx2
import pytest

from arrchimedes.approval import Gate
from arrchimedes.client import Problem
from arrchimedes.config import SERVICES

TITLE = {
    "id": 1,
    "title": "Sample",
    "year": 2000,
    "monitored": True,
    "hasFile": False,
    "seasons": [{"seasonNumber": 1}],
    "alternateTitles": [{"title": "Test"}],
    "statistics": {"episodeFileCount": 1, "episodeCount": 5},
}
EP = {
    "id": 2,
    "title": "Pilot",
    "seasonNumber": 1,
    "episodeNumber": 1,
    "hasFile": False,
    "series": TITLE,
}
PAGE = {"records": [{**EP, "episode": EP, "movie": TITLE}], "totalRecords": 1}
TAG = {"id": 1, "label": "blue"}
REQUEST = {"type": "movie", "id": 1, "status": 2, "media": {"tmdbId": 1, "status": 5}}
HASH = "1" * 40
JOB = "SABnzbd_nzo_fixture"
ROWS = {"data": [{"title": "Sample", "id": 1}], "total": 1}
META = {"size": 1, "Metadata": [{"ratingKey": "1", "title": "Sample"}]}
CASES = []


def case(name, args, *requests):
    CASES.append((name, args, requests))


def arr_cases(name):
    def add(label, args, *calls):
        case(name + "_" + label, args, *calls)

    add(
        "health", {}, ("GET system/status", {"version": "1"}), ("GET health", [{"type": "warning"}])
    )
    add("tags", {}, ("GET tag", [TAG]))
    add("create_tag", {"label": "blue"}, ("POST tag", TAG))
    add("delete_tag", {"tag_id": 1}, ("DELETE tag/1", None))
    add("history", {}, ("GET history", PAGE))
    if name == "prowlarr":
        add("indexers", {}, ("GET indexer", [{"id": 1, "fields": [{"value": "secret"}]}]))
        add("status", {}, ("GET indexerstatus", [{"indexerId": 1}]))
        add("stats", {}, ("GET indexerstats", {"indexers": [{"indexerId": 1}]}))
        add(
            "search",
            {"query": "test"},
            ("GET search", [{"title": "Example", "downloadUrl": "secret"}]),
        )
        add(
            "edit_indexer",
            {"indexer_id": 1, "enabled": False, "priority": 5},
            ("PUT indexer/bulk", []),
        )
        add("sync", {"operation": "sync"}, ("POST command", {"id": 1}))
        return
    tv = name == "sonarr"
    key = "series" if tv else "movie"
    lookup = {("tvdbId" if tv else "tmdbId"): 1, "title": "Test"}
    add(
        "library",
        {"query": "test", "missing_only": True},
        ("GET " + key, [TITLE, {**TITLE, "title": "Different", "alternateTitles": []}]),
    )
    add(
        "details",
        {"item_id": 1},
        (f"GET {key}/1", {**TITLE, "movieFile": {"quality": {"quality": {"name": "HD"}}}}),
    )
    add("lookup", {"query": "Test"}, (f"GET {key}/lookup", [lookup]))
    add("options", {}, ("GET rootfolder", [{"id": 1}]), ("GET qualityprofile", [{"id": 2}]))
    add("queue", {}, ("GET queue", PAGE))
    add("calendar", {"start": "2026-02-15"}, ("GET calendar", [EP if tv else TITLE]))
    add(
        "add",
        {"external_id": 1, "root_id": 1, "quality_profile_id": 2},
        (f"GET {key}/lookup", [lookup]),
        ("GET rootfolder", [{"id": 1, "path": "/root"}]),
        ("POST " + key, TITLE),
    )
    add(
        "edit",
        {"item_id": 1, "monitored": False, "quality_profile_id": 2, "tag_ids": [4]},
        (f"PUT {key}/editor", None),
    )
    add("remove", {"item_id": 1}, (f"DELETE {key}/1", None))
    add("command", {"item_id": 1, "operation": "search"}, ("POST command", {"id": 1}))
    add("remove_queue", {"queue_id": 1}, ("DELETE queue/1", None))
    if tv:
        add("episodes", {"series_id": 1, "season": 1}, ("GET episode", [EP]))
        add("missing", {}, ("GET wanted/missing", {"totalRecords": 1, "records": [EP]}))
        add(
            "monitor_episodes",
            {"episode_ids": [1], "monitored": True},
            ("PUT episode/monitor", None),
        )
        add("search_episodes", {"episode_ids": [1]}, ("POST command", {"id": 1}))


for app in ("sonarr", "radarr", "prowlarr"):
    arr_cases(app)

case("seerr_request_counts", {}, ("GET request/count", {"total": 1}))
case(
    "seerr_requests",
    {},
    ("GET request", {"pageInfo": {"results": 1}, "results": [REQUEST]}),
    ("GET movie/1", {"title": "Sample"}),
)
case(
    "seerr_request_status",
    {"request_id": 1},
    ("GET request/1", REQUEST),
    ("GET movie/1", {"title": "Test"}),
)
case(
    "seerr_search",
    {"query": "test"},
    ("GET search", {"results": [{"id": 1, "mediaType": "tv", "name": "Query"}], "totalPages": 1}),
)
case(
    "seerr_details",
    {"media_type": "tv", "tmdb_id": 1},
    ("GET tv/1", {"id": 1, "mediaInfo": {"requests": [REQUEST]}}),
)
case(
    "seerr_issues",
    {},
    ("GET issue", {"pageInfo": {"results": 1}, "results": [{"id": 1, "media": {"tmdbId": 3}}]}),
)
case(
    "seerr_request",
    {"media_type": "tv", "tmdb_id": 1, "seasons": [1], "server_id": 0},
    ("POST request", {**REQUEST, "type": "tv"}),
)
for op in ("approve", "decline", "retry", "delete"):
    case(
        "seerr_manage_request",
        {"request_id": 1, "operation": op},
        ("DELETE request/1" if op == "delete" else "POST request/1/" + op, None),
    )
case(
    "seerr_report_issue",
    {"media_id": 1, "issue_type": "audio", "message": "Quiet"},
    ("POST issue", {"id": 1}),
)
case("seerr_set_issue", {"issue_id": 3, "status": "open"}, ("POST issue/3/open", None))

case("plex_libraries", {}, ("GET library/sections", {"Directory": [{"key": "1"}]}))
case("plex_browse", {"section_id": 1}, ("GET library/sections/1/all", META))
case("plex_recent", {}, ("GET library/recentlyAdded", META))
case("plex_search", {"query": "movie"}, ("GET hubs/search", {"Hub": [META]}))
case("plex_item", {"rating_key": 1}, ("GET library/metadata/1", META))
case("plex_sessions", {}, ("GET status/sessions", META))
case("plex_playlists", {}, ("GET playlists", META))
case("plex_scan", {"section_id": 1}, ("GET library/sections/1/refresh", None))
case("plex_watched", {"rating_key": 1, "watched": False}, ("GET :/unscrobble", None))
case("plex_rate", {"rating_key": 1, "rating": 9}, ("PUT :/rate", None))
case(
    "plex_create_playlist",
    {"title": "Playlist", "rating_keys": [1, 2]},
    ("GET identity", {"machineIdentifier": "id"}),
    ("POST playlists", META),
)
case("plex_delete_playlist", {"playlist_id": 1}, ("DELETE playlists/1", None))

case(
    "tautulli_status",
    {},
    ("GET get_tautulli_info", {"tautulli_version": "1"}),
    ("GET server_status", {"connected": True}),
)
case(
    "tautulli_activity",
    {},
    ("GET get_activity", {"sessions": [{"title": "Sample", "ip_address": "secret"}]}),
)
case("tautulli_users", {}, ("GET get_users", [{"user_id": 1, "email": "secret"}]))
case("tautulli_libraries", {}, ("GET get_libraries", [{"section_id": 2}]))
case("tautulli_history", {}, ("GET get_history", {**ROWS, "recordsFiltered": 1}))
case("tautulli_recent", {}, ("GET get_recently_added", {"recently_added": [TITLE]}))
case("tautulli_stats", {}, ("GET get_home_stats", {"rows": [TITLE]}))
case("tautulli_refresh", {"target": "users"}, ("GET refresh_users_list", {}))
case("tautulli_terminate", {"session_key": 1}, ("GET terminate_session", {}))
case("tautulli_delete_history", {"row_ids": [1]}, ("GET delete_history", {}))

case("bazarr_status", {}, ("GET system/status", {"data": {"bazarr_version": "1"}}))
case("bazarr_profiles", {}, ("GET system/languages/profiles", [{"profileId": 1}]))
case("bazarr_tasks", {}, ("GET system/tasks", {"data": [{"job_id": "check_health"}]}))
case("bazarr_run_task", {"job": "check_health"}, ("POST system/tasks", None))
for kind, path in [("movie", "movies"), ("series", "series")]:
    case("bazarr_library", {"kind": kind}, ("GET " + path, ROWS))
    case(
        "bazarr_subtitles",
        {"kind": kind, "item_id": 1, "operation": "sync"},
        ("PATCH " + path, None),
    )
    case(
        "bazarr_set_profile", {"kind": kind, "item_id": 1, "profile_id": 2}, ("POST " + path, None)
    )
for suffix in ("wanted", "history"):
    case("bazarr_" + suffix, {"kind": "episodes"}, ("GET episodes/" + suffix, ROWS))

case(
    "qbittorrent_transfer",
    {},
    ("GET app/version", "v5.2"),
    ("GET transfer/info", {"connection_status": "connected"}),
)
case("qbittorrent_torrents", {}, ("GET torrents/info", [{"hash": HASH, "tracker": "secret"}]))
case("qbittorrent_files", {"torrent_hash": HASH}, ("GET torrents/files", [{"index": 1}]))
case("qbittorrent_labels", {}, ("GET torrents/categories", {"test": {}}), ("GET torrents/tags", []))
case(
    "qbittorrent_control", {"torrent_hash": HASH, "operation": "stop"}, ("POST torrents/stop", None)
)
case("qbittorrent_add", {"info_hash": HASH}, ("POST torrents/add", "Ok."))
case("qbittorrent_delete", {"torrent_hash": HASH}, ("POST torrents/delete", None))
case(
    "qbittorrent_label",
    {"torrent_hash": HASH, "operation": "addTags", "label": "OK"},
    ("POST torrents/addTags", None),
)
case(
    "qbittorrent_manage_tag",
    {"tag": "test", "operation": "delete"},
    ("POST torrents/deleteTags", None),
)
case(
    "qbittorrent_speed",
    {"direction": "upload", "bytes_per_second": 2000},
    ("POST transfer/setUploadLimit", None),
)

GUID = "00000000-1111-4222-aa33-bbbbbbbbbbbb"
case("sabnzbd_inbox", {})
case(
    "sabnzbd_add",
    {"filename": "example.nzb", "sha256": hashlib.sha256(b"sample").hexdigest()},
    ("POST addfile", {"status": True, "nzo_ids": [GUID]}),
)
case("sabnzbd_job", {"operation": "delete", "job_id": GUID}, ("POST queue", {"status": True}))
case("sabnzbd_queue", {}, ("GET queue", {"queue": {"paused": False, "slots": [{"nzo_id": JOB}]}}))
case(
    "sabnzbd_history",
    {},
    ("GET history", {"history": {"noofslots": 1, "slots": [{"name": "test"}]}}),
)
case("sabnzbd_info", {}, ("GET version", {"version": "4"}), ("GET get_cats", {"categories": []}))
case("sabnzbd_pause", {"operation": "pause"}, ("POST pause", {"status": True}))
case("sabnzbd_pause", {"operation": "resume", "job_id": JOB}, ("POST queue", {"status": True}))
for operation, mode in [("retry", "retry"), ("top", "switch"), ("delete", "queue")]:
    case("sabnzbd_job", {"operation": operation, "job_id": JOB}, ("POST " + mode, {"status": True}))
case("sabnzbd_category", {"job_id": JOB, "category": "tv"}, ("POST change_cat", {"status": True}))
case("sabnzbd_speed", {"percent": 10}, ("POST config", {"status": True}))


def response(service, body):
    if body is None:
        return httpx2.Response(204)
    if isinstance(body, str):
        return httpx2.Response(200, text=body)
    if service == "tautulli":
        body = {"response": {"result": "success", "data": body}}
    elif service == "plex":
        body = {"MediaContainer": body}
    return httpx2.Response(200, json=body)


@pytest.mark.parametrize(("name", "args", "calls"), CASES, ids=[x[0] for x in CASES])
async def test_actions(all_tools, name, args, calls):
    catalog, requests, responses = all_tools
    gate = Gate(catalog)
    service = name.split("_")[0]
    responses.extend(response(service, body) for _, body in calls)
    result = await gate.call(name, args)
    if catalog.actions[name].write:
        assert not requests and result["state"] == "pending"
        result = (await gate.decide(result["request_id"], True))["result"]
    assert result is not None and "secret" not in str(result)
    assert len(requests) == len(calls) and not responses
    for req, (spec, _) in zip(requests, calls, strict=True):
        method, path = spec.split()
        assert req.method == method and req.url.host == service + ".invalid"
        if service in ("tautulli", "sabnzbd"):
            assert req.url.params["cmd" if service == "tautulli" else "mode"] == path
            path = ""
        assert req.url.path == ("/prefix/" + SERVICES[service] + "/" + path).replace(
            "//", "/"
        ).rstrip("/")
        key = service + "-key"
        if service == "sabnzbd":
            assert req.url.params["apikey"] == key
        elif service == "qbittorrent":
            assert req.headers["Authorization"] == "Bearer " + key
        else:
            assert req.headers["X-Plex-Token" if service == "plex" else "X-Api-Key"] == key
    if name == "sabnzbd_inbox":
        assert result["items"][0]["filename"] == "example.nzb"
        return
    last = requests[-1]
    if name == "sabnzbd_add":
        assert last.url.params["priority"] == "-2"
        assert b'filename="example.nzb"' in last.content and b"sample" in last.content
        assert result["nzo_ids"] == [GUID]
    if name == "sabnzbd_job":
        assert last.url.params["value"] == args["job_id"]
    if name in ("sonarr_remove", "radarr_remove"):
        assert last.url.params["deleteFiles"] == "false"
    if name == "qbittorrent_delete":
        assert parse_qs(last.content.decode())["deleteFiles"] == ["false"]
    if name == "seerr_request":
        assert json.loads(last.content) == {
            "mediaType": "tv",
            "mediaId": 1,
            "seasons": [1],
            "is4k": False,
            "serverId": 0,
        }
    if name in ("radarr_add", "sonarr_add"):
        payload = json.loads(last.content)
        assert payload["rootFolderPath"] == "/root" and payload["qualityProfileId"] == 2
        assert False in payload["addOptions"].values()
    if name == "sonarr_library":
        assert result["total"] == 1 and result["items"][0]["id"] == 1


async def test_every_tool_has_a_contract(all_tools):
    catalog, _, _ = all_tools
    assert set(catalog.actions) == {c[0] for c in CASES} | {
        "stack_find",
        "stack_queues",
        "stack_status",
    }


async def test_stack(all_tools):
    catalog, _, responses = all_tools
    gate = Gate(catalog)
    responses.extend(
        [
            response("plex", {"Hub": [META]}),
            response("radarr", [TITLE]),
            httpx2.Response(503),
            response("sonarr", [TITLE]),
        ]
    )
    result = await gate.call("stack_find", {"query": "Sample"})
    assert result["seerr_search"] == {"error": "seerr: HTTP 503"}
    assert result["radarr_library"]["total"] == 1
    responses.extend(
        [
            response("qbittorrent", []),
            response("radarr", PAGE),
            response("sabnzbd", {"queue": {"slots": []}}),
            response("sonarr", PAGE),
        ]
    )
    assert len(await gate.call("stack_queues", {})) == 4


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("sonarr_calendar", {"start": "yesterday"}),
        ("radarr_edit", {"item_id": 1}),
        ("prowlarr_edit_indexer", {"indexer_id": 1}),
        ("seerr_request", {"media_type": "tv", "tmdb_id": 1}),
    ],
)
async def test_no_ops(all_tools, name, args):
    catalog, requests, _ = all_tools
    action = catalog.actions[name]
    with pytest.raises(Problem):
        await catalog.execute(action, action.parse(args))
    assert not requests


async def test_status_honors_allowlist():
    from conftest import env_for

    from arrchimedes.config import load
    from arrchimedes.services import build

    def upstream(req):
        match req.url.host:
            case "plex.invalid":
                return response("plex", {"Directory": [{"key": "1", "title": "Private"}]})
            case "seerr.invalid":
                return httpx2.Response(403)
            case "sabnzbd.invalid":
                return response("sabnzbd", {"version": "4", "categories": ["internal"]})
            case "bazarr.invalid":
                return response("bazarr", {})
        raise AssertionError("Unlisted integration")

    env = env_for("sonarr", "seerr", "plex", "sabnzbd", "bazarr")
    env["ARRCHIMEDES_TOOLS"] = (
        "stack_status,seerr_request_counts,plex_libraries,sabnzbd_info,bazarr_status"
    )
    catalog = build(load(env), httpx2.MockTransport(upstream))
    try:
        assert await Gate(catalog).call("stack_status", {}) == {
            "plex_libraries": {"sections": 1},
            "seerr_request_counts": {"error": "seerr: HTTP 403"},
            "sabnzbd_info": {"version": "4"},
            "bazarr_status": {"error": "Unexpected upstream response"},
        }
    finally:
        await catalog.close()
