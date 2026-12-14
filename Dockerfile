# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.13.15@sha256:9e1afff0fa28872489c48436636abdb8b81f1a7cb4ad2052e73cb28b834f0027 AS uv
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH="/app/.venv/bin:$PATH"
WORKDIR /app
FROM base AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project
COPY src/ src/
COPY README.md LICENSE ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-editable

FROM base
LABEL org.opencontainers.image.source="https://github.com/chase-roohms/arrchimedes" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.description="Modular media automation MCP server"
COPY --from=builder /app/.venv /app/.venv
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --start-period=10s --timeout=5s --retries=3 \
  CMD ["python","-c","import urllib.request as u;u.urlopen('http://127.0.0.1:8000/healthz',timeout=3)"]
ENTRYPOINT ["arrchimedes"]
CMD ["serve","--host","0.0.0.0"]
