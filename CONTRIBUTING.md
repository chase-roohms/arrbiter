# Contributing

Install uv and Docker with Buildx and Compose. Run the same checks as CI from the repository root.

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run pytest --cov=arrchimedes --cov-report=term-missing
uv run python scripts/catalog.py
ARRCHIMEDES_ENV_FILE=.env.example docker compose --env-file .env.example config --quiet
docker build -t arrchimedes:test .
python3 scripts/smoke.py arrchimedes:test
python3 scripts/drift.py --jobs 2
```

The fast suite runs without service credentials. It tests discovery, request validation, approval boundaries, transport behavior and HTTP contracts. The combined line and branch coverage threshold is 90%. Add an independent request expectation in `tests/test_contracts.py` for each new handler. Update `scripts/probe.py` with offline fixture checks and regenerate [the reference](docs/tools.md). Keep field projections explicit. Treat any action with side effects as a write even when the upstream uses GET.

## Live API drift checks

Run `python3 scripts/drift.py sonarr seerr` to check just those two services. The script resolves each upstream `latest` manifest at run time, pulls it by digest and records the results in `drift-results/images.json`. Docker reuses local layers. On hosted runners, CI restores saved images, loads them into Docker and saves new archives when the digest set changes. Manifest lookups and image pulls get up to three attempts with backoff. Persistent registry failures fail the check. Probe operations run once.

Every fixture gets a fresh internal Docker network. Probes share only the fixture’s network namespace. They use disposable credentials, no published service ports and no host data mounts. Seerr receives a local test user, request and issue. Plex runs unclaimed with an empty library. Probes exercise reads and approved writes such as tag round trips and queue state changes. Teardown removes containers, anonymous volumes and networks. Allow several GB for the images. Use an isolated development machine or a disposable CI runner.

This checks actual offline behavior against current upstream releases. Routes requiring a claimed Plex account, third-party metadata, populated media libraries or real downloads also have mocked contracts. The live suite does not perform those external actions.

## Releases

Pull requests, pushes to main, version tags and nightly runs use the same test and fixture jobs. Only pushes can publish. Main produces `edge` and a commit tag. Set the version in `pyproject.toml`, refresh `uv.lock` and push a matching `vMAJOR.MINOR.PATCH` tag from a tested commit to publish a versioned image and `latest`. CI builds Linux amd64 and arm64 images with provenance and an SBOM. Native runners pull the published digest and smoke-test both architectures. After both pass on a release tag, CI creates the GitHub release. Supply curated notes in `docs/releases/vMAJOR.MINOR.PATCH.md` before tagging, or GitHub will generate them.
