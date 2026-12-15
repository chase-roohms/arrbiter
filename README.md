# <img src="docs/assets/arrchimedes.png" width="36" height="36" align="absmiddle" alt=""> Arrchimedes

[![CI](https://github.com/chase-roohms/arrchimedes/actions/workflows/ci.yml/badge.svg)](https://github.com/chase-roohms/arrchimedes/actions/workflows/ci.yml) [![MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE) [Container image](https://github.com/chase-roohms/arrchimedes/pkgs/container/arrchimedes) · [Tool reference](docs/tools.md) · [Testing and API drift](CONTRIBUTING.md)

Arrchimedes is a Model Context Protocol server for a media stack. Ask a client to find a movie across services, explain a stalled import or check what’s playing. Choose who approves changes when you enable writes.

One container serves any combination of the nine integrations. Each integration starts **read-only** and appears only when it has a URL and credentials. There’s no database to maintain. Use Streamable HTTP with a dedicated bearer token or run locally over stdio.

## Quick start

Requires Docker with Compose. The image supports Linux on amd64 and arm64.

```sh
git clone https://github.com/chase-roohms/arrchimedes.git
cd arrchimedes
umask 077
cp .env.example .env
openssl rand -hex 32
```

Put the generated value in `ARRCHIMEDES_TOKEN` in `.env`. Add at least one service. For example, if Sonarr is listening on the Docker host, set these two variables using its real API key.

```dotenv
SONARR_URL=http://host.docker.internal:8989
SONARR_API_KEY=replace-with-your-sonarr-key
```

```sh
docker compose pull
docker compose up -d --wait
docker compose exec arrchimedes arrchimedes tools
curl -fsS http://127.0.0.1:8000/healthz
```

Set your MCP client’s transport to **Streamable HTTP**, URL to `http://127.0.0.1:8000/mcp` and header to `Authorization: Bearer <ARRCHIMEDES_TOKEN>`. Use your client’s secret store. Try “Check Sonarr health and list the five most recent imports.” The health endpoint reports process liveness only. A service tool call tests the upstream credentials.

Compose publishes on loopback. For a remote client, put the endpoint behind HTTPS, add the externally visible hostname to `ARRCHIMEDES_HOSTS` and forward the Authorization header. Use an authenticated gateway for clients requiring OAuth. See [security and network boundaries](SECURITY.md).

## Choose your tools

Use the service base URL, including any reverse proxy path prefix. Arrchimedes appends the API path. A service in a Docker network can use a hostname like `http://sonarr:8989` when Arrchimedes joins that same network. Inside a container, `localhost` refers to the container itself.

| Integration | Base URL variable | Credential | Examples of available operations |
| --- | --- | --- | --- |
| Sonarr | `SONARR_URL` | `SONARR_API_KEY` | Find missing episodes, monitor individual episodes, add series, manage tags and imports |
| Radarr | `RADARR_URL` | `RADARR_API_KEY` | Check release dates, add movies, edit quality profiles on titles, rescan |
| Seerr | `SEERR_URL` | `SEERR_API_KEY` | Search, file requests, approve or decline requests, resolve issues |
| Tautulli | `TAUTULLI_URL` | `TAUTULLI_API_KEY` | Inspect streams and history, refresh data, end a session |
| Plex | `PLEX_URL` | `PLEX_TOKEN` | Browse sections, scan a library, rate items, mark watched, create playlists |
| Bazarr | `BAZARR_URL` | `BAZARR_API_KEY` | Find missing subtitles, set language profiles, run tasks |
| Prowlarr | `PROWLARR_URL` | `PROWLARR_API_KEY` | Search indexers, inspect failures, change priority, sync |
| qBittorrent | `QBITTORRENT_URL` | `QBITTORRENT_API_KEY` or `QBITTORRENT_USERNAME` and `QBITTORRENT_PASSWORD` | Inspect queues, add a hash, control torrents, change limits and labels |
| SABnzbd | `SABNZBD_URL` | `SABNZBD_API_KEY` | Check jobs and history, pause, resume, retry, change categories and speed |

Use qBittorrent 5+ for start and stop. Use username and password for versions before 5.2. A secret can also come from a mounted file, for example `PLEX_TOKEN_FILE=/run/secrets/plex`. Configure either the value or its file. Make the file readable by UID 10001.

`stack_status` checks enabled services in parallel and reports failures individually. `stack_find` combines at least two of Sonarr, Radarr, Plex and Seerr. `stack_queues` compares at least two of Sonarr, Radarr, qBittorrent and SABnzbd. Individual tools keep their service prefix and return selected fields. External catalog searches may contact metadata providers or indexers through your service.

For a smaller tool list, set an exact allowlist. This example exposes just three tools.

```dotenv
ARRCHIMEDES_TOOLS=sonarr_queue,radarr_queue,stack_queues
```

Include the component tools for combined searches. Invalid names and unavailable tools fail startup. Run `docker compose up -d --wait` after changing configuration and refresh your client’s tool list. For separate assistant roles, run separate instances with distinct tokens and allowlists.

## Approve a change

Enable writes by service with `ARRCHIMEDES_WRITES=sonarr,radarr`. Narrow the list with `ARRCHIMEDES_TOOLS` if needed. Choose a policy, run `docker compose up -d --wait` and refresh tool discovery in your MCP host. Selecting an approval mode alone leaves writes disabled.

| `ARRCHIMEDES_APPROVAL` | What happens when you ask to create a Sonarr tag |
| --- | --- |
| `operator` (default) | The server stages a proposal. An operator reviews and approves it in the container. |
| `host` | Your MCP host applies its permission settings to `sonarr_create_tag` and its arguments. Arrchimedes creates the tag as soon as the call arrives. |
| `client` | The server stages a proposal. The MCP client can call `arrchimedes_confirm` or `arrchimedes_cancel` with the request ID. |

### Use your MCP host’s permissions

For a trusted host that handles approvals, put both settings in `.env`. For example, to allow Sonarr writes only, use the following configuration.

```dotenv
ARRCHIMEDES_WRITES=sonarr
ARRCHIMEDES_APPROVAL=host
```

**Anyone with the bearer token can run enabled writes directly in host mode.** The host decides which actions need a prompt. Check its permission settings and restrict access through any gateway. There is no second approval, pending ID or operator socket. The tool list still identifies writes and flags destructive operations. If a call times out, check the resulting state before trying again.

### Review proposals

In operator and client modes a write returns a pending request ID, the normalized arguments and the remaining review time. Review the target and flags before approval. In operator mode, substitute the actual request ID below. Approval shows the proposal again and requires typing `approve`.

```sh
docker compose exec arrchimedes arrchimedes pending
docker compose exec arrchimedes arrchimedes show REQUEST_ID
docker compose exec arrchimedes arrchimedes approve REQUEST_ID
# To decline a pending proposal instead
docker compose exec arrchimedes arrchimedes reject REQUEST_ID
```

In both modes the client can check `arrchimedes_status`. **Only enable client mode if your MCP host enforces human approval of the specific proposal.** Any bearer holder can confirm in this mode.

A proposal expires after five minutes. Approval consumes the ID before the upstream call. If the result is uncertain, check upstream state before proposing another change. Submitted operations such as scans can continue in the service. Restarting discards pending requests. Run one process per instance.

### Optional SABnzbd inbox

For reviewed NZB uploads, make a dedicated directory available read-only. Add a `compose.override.yaml` alongside the supplied Compose file.

```yaml
services:
  arrchimedes:
    environment:
      SABNZBD_INBOX: /inbox
    volumes:
      - ./nzb-inbox:/inbox:ro
```

Create `nzb-inbox` and put only trusted NZB files there. Give UID 10001 read access. `sabnzbd_inbox` lists filenames, sizes and SHA-256 digests. After you opt in to SABnzbd writes, `sabnzbd_add` can submit a file up to 16 MiB. It checks the digest again before submission, skips symlinks and starts jobs paused by default. Other SABnzbd tools work without a mount.

## Other deployment options

Pin a release with `ARRCHIMEDES_IMAGE=ghcr.io/chase-roohms/arrchimedes:0.2.0` in `.env`. `latest` tracks releases. `edge` tracks tested pushes to main. For stdio, give the MCP host a command like the following with an absolute path to a private env file containing just the required services and policies.

```sh
docker run --rm -i --env-file /absolute/path/to/arrchimedes.env ghcr.io/chase-roohms/arrchimedes:latest stdio
```

Stdio uses local process access. It doesn’t require an HTTP token. For operator approval, give the running container a unique name and use `docker exec -it NAME arrchimedes approve REQUEST_ID`.

| Optional setting | Default | Effect |
| --- | --- | --- |
| `ARRCHIMEDES_HOSTS` | Loopback names and `arrchimedes` in Compose | Comma-separated HTTP hostnames without ports |
| `ARRCHIMEDES_BIND`, `ARRCHIMEDES_PORT` | `127.0.0.1`, `8000` | Compose host-side address and port |
| `ARRCHIMEDES_TIMEOUT` | `20` | Per-request timeout in seconds, 1–120 |
| `ARRCHIMEDES_TTL` | `300` | Proposal lifetime in seconds, 30–900 |
| `ARRCHIMEDES_SOCKET` | `/tmp/arrchimedes/operator.sock` | Local operator socket in a private directory |

See the [complete tool list](docs/tools.md) for arguments and write boundaries. Arrchimedes exposes typed operations. It has no general-purpose HTTP or shell tool. Each instance supports one endpoint per service.

## License

[MIT](LICENSE)
