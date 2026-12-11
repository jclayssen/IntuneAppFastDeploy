# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183

# Each base image is pinned to a digest, so the published image is built from exactly
# what its pull request tested. Renovate opens a pull request for a new version, and for
# a new digest of the same tag (a base image rebuilt with its security patches). The
# Debian security updates out before that rebuild are applied below, at build time.
FROM ghcr.io/astral-sh/uv:0.13.14@sha256:c27ad011934a5ce853963fef628d402706dac38f6621bf9ccdae416e8fb225e8 AS uv

FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e
LABEL org.opencontainers.image.title="IntuneAppFastDeploy" \
      org.opencontainers.image.description="Publish and update MSI/EXE applications in Microsoft Intune from a download link" \
      org.opencontainers.image.licenses="MIT"
# Debian publishes a security fix days or weeks before the base image is rebuilt with
# it: apply the ones out at build time, so a pinned base image does not hold them back.
RUN apt-get update \
 && apt-get upgrade -y --no-install-recommends \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    CONFIG_DIR=/config \
    WORK_DIR=/tmp/iafd
# Any unprivileged user works: docker-compose.yml runs the container as the owner of
# the config folder so the files written there stay yours.
USER 10001:10001
EXPOSE 8080
VOLUME ["/config"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"]
CMD ["python", "-m", "iafd.web"]
