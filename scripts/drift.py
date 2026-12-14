"""Boot disposable upstream containers and exercise the built image, without host mounts."""

import argparse
import concurrent.futures
import json
import os
import re
import secrets
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

PORTS = dict(
    sonarr=8989,
    radarr=7878,
    seerr=5055,
    bazarr=6767,
    plex=32400,
    tautulli=8181,
    qbittorrent=8080,
    sabnzbd=8080,
    prowlarr=9696,
)
PROBE = Path(__file__).with_name("probe.py").read_text()
SEED = """
const db=new (require('node:sqlite').DatabaseSync)('/app/config/db/db.sqlite3');
db.exec(`
BEGIN;
INSERT INTO user(id,email,permissions,avatar,userType) VALUES(1,'fixture@example.invalid',2,'',2);
INSERT INTO media(id,mediaType,tmdbId) VALUES(1,'movie',123);
INSERT INTO media_request(id,status,type,mediaId,requestedById) VALUES(1,1,'movie',1,1);
INSERT INTO issue(id,issueType,mediaId,createdById) VALUES(1,1,1,1);
COMMIT;
`);
"""
READY = """
import socket,sys,time
for i in range(90):
    try:
        with socket.create_connection(('127.0.0.1',int(sys.argv[1])),2): break
    except OSError: time.sleep(1)
else: sys.exit('Application did not start within 90 seconds')
"""


def docker(*cmd, stdin=None, timeout=180):
    return subprocess.run(
        ["docker", *cmd],
        input=stdin,
        capture_output=True,
        check=True,
        text=True,
        timeout=timeout,
    ).stdout.strip()


def credentials(container, name):
    def read(path):
        return docker("exec", container, "cat", path)

    if name in ("sonarr", "radarr", "prowlarr"):
        return ET.fromstring(read("/config/config.xml")).findtext("ApiKey")
    if name == "seerr":
        return json.loads(read("/app/config/settings.json"))["main"]["apiKey"]
    if name == "bazarr":
        return re.search(r"(?m)^  apikey: ([a-zA-Z0-9]+)", read("/config/config/config.yaml"))[1]
    if name == "qbittorrent":
        log = subprocess.run(
            ["docker", "logs", container],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=True,
        ).stdout
        return re.search(r"temporary password is provided for this session:\s*(\S+)", log)[1]
    if name == "plex":
        return "unclaimed-local"
    path = "/config/config.ini" if name == "tautulli" else "/config/sabnzbd.ini"
    return re.search(r"(?m)^api_key = (\w+)", read(path))[1]


def registry(name, *cmd, timeout):
    # These are idempotent image operations. Never retry a probe or submit a write twice.
    for attempt in range(1, 4):
        try:
            return docker(*cmd, timeout=timeout)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            # Docker diagnostics may contain registry credentials or signed URLs.
            reason = "timeout"
            if isinstance(exc, subprocess.CalledProcessError):
                status = re.search(r"\b(?:4|5)\d{2}\b", exc.stderr or "")
                reason = f"registry status {status[0]}" if status else f"exit {exc.returncode}"
            print(f"{name}: {cmd[0]} attempt {attempt}/3 failed ({reason})", file=sys.stderr)
            if attempt == 3:
                raise
            time.sleep(3**attempt + secrets.randbelow(3))


def resolve(name):
    repo = "ghcr.io/seerr-team/seerr" if name == "seerr" else "ghcr.io/linuxserver/" + name
    # Resolve latest on every run. A local or restored layer cache never selects the version.
    manifest = registry(name, "buildx", "imagetools", "inspect", repo + ":latest", timeout=45)
    match = re.search(r"(?m)^Digest:\s+(sha256:[a-f0-9]{64})\s*$", manifest)
    if not match:
        raise RuntimeError("Missing image digest in registry manifest")
    digest = match[1]
    ref = repo + "@" + digest
    print(f"{name}: latest = {ref}", flush=True)
    registry(name, "pull", ref, timeout=240)
    return ref


def check(name, candidate, cache):
    ref = resolve(name)
    if cache:
        folder = Path(cache)
        folder.mkdir(parents=True, exist_ok=True)
        # Save a tagged image so Docker can import it into a clean daemon.
        target = folder / (name + ".tar")
        marker = folder / (name + ".digest")
        if not target.exists() or not marker.exists() or marker.read_text() != ref:
            tag = "arrchimedes-cache/" + name + ":latest"
            docker("tag", ref, tag)
            docker("save", "-o", str(target), tag, timeout=300)
            marker.write_text(ref)
    prefix = "arrchimedes-fixture-" + secrets.token_hex(8)
    network = docker("network", "create", "--internal", prefix)
    container = None
    try:
        container = docker(
            "run",
            "-d",
            "--name",
            prefix,
            "--network",
            network,
            "--dns",
            "127.0.0.1",
            "-e",
            "PUID=1000",
            "-e",
            "PGID=1000",
            "-e",
            "TZ=Etc/UTC",
            "-e",
            "VERSION=docker",
            ref,
        )
        # Share only this throwaway container's loopback, including for unclaimed Plex.
        runner = [
            "run",
            "--rm",
            "-i",
            "--network",
            "container:" + container,
            "--entrypoint",
            "python",
            candidate,
            "-c",
        ]
        docker(*runner, READY, str(PORTS[name]))
        for _ in range(20):
            try:
                key = credentials(container, name)
                if key:
                    break
            except (subprocess.CalledProcessError, ValueError, KeyError, ET.ParseError, TypeError):
                pass
            time.sleep(1)
        else:
            raise RuntimeError("Could not bootstrap fixture credentials")
        if name == "seerr":
            docker("exec", container, "node", "-e", SEED)
        env = {name.upper() + "_URL": "http://127.0.0.1:" + str(PORTS[name])}
        if name == "qbittorrent":
            env.update(QBITTORRENT_USERNAME="admin", QBITTORRENT_PASSWORD=key)
        else:
            env["PLEX_TOKEN" if name == "plex" else name.upper() + "_API_KEY"] = key
        try:
            result = docker(*runner, PROBE, stdin=json.dumps([name, env]))
        except subprocess.CalledProcessError as exc:
            print(
                (exc.stdout + "\n" + exc.stderr).replace(key, "[redacted]")[-2500:], file=sys.stderr
            )
            raise RuntimeError(f"{name}: contract probe failed") from None
        print(f"{name}: passed {len(result.splitlines())} calls", flush=True)
        return ref
    finally:
        try:
            if container:
                docker("rm", "-fv", container)
        finally:
            docker("network", "rm", network)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", default="arrchimedes:test")
    parser.add_argument("--cache", help="Optional directory for CI layer archives")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("services", nargs="*")
    args = parser.parse_args()
    services = set(args.services or PORTS)
    if services - PORTS.keys() or not 1 <= args.jobs <= 9:
        parser.error("Unknown service or invalid parallelism")
    docker("image", "inspect", args.image, "--format", "{{.Id}}")
    report = {}
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        futures = {pool.submit(check, n, args.image, args.cache): n for n in sorted(services)}
        for future in concurrent.futures.as_completed(futures):
            name = futures[future]
            try:
                report[name] = future.result()
            except Exception as exc:
                print(f"{name}: {type(exc).__name__} in fixture or API check", file=sys.stderr)
                if isinstance(exc, subprocess.CalledProcessError):
                    # Never dump app config, environment, or generated passwords.
                    print(f"Docker command {exc.cmd[1]} exited {exc.returncode}", file=sys.stderr)
                report[name] = None
    output = Path("drift-results")
    output.mkdir(exist_ok=True)
    (output / "images.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    if args.cache and os.environ.get("GITHUB_OUTPUT"):
        import hashlib

        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
            print(
                "digest=" + hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest(),
                file=out,
            )
    if not all(report.values()):
        sys.exit(
            "API drift or fixture failure: " + ", ".join(k for k, v in report.items() if not v)
        )


if __name__ == "__main__":
    main()
