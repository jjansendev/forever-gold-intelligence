# Forever Gold Intelligence — hosted server (Railway or Render). Stdlib only: no pip install needed.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    GOLDINTEL_DB=/data/goldintel.db \
    GOLDINTEL_HOST=0.0.0.0 \
    PORT=8765

WORKDIR /app
COPY core/goldintel ./core/goldintel
COPY web ./web
# the one version source (GI-083): the server reads its version from the addon TOC
COPY addon/GoldIntel/GoldIntel.toc ./addon/GoldIntel/GoldIntel.toc
# GI-110 (decision 10): the server runs as an unprivileged user, not root. /data belongs to it; a volume
# the host mounts there must be writable by uid 10001 (see docs/DEPLOYMENT.md, "Container user").
RUN groupadd --system --gid 10001 goldintel \
 && useradd --system --uid 10001 --gid 10001 --home-dir /data --no-create-home --shell /usr/sbin/nologin goldintel \
 && mkdir -p /data && chown 10001:10001 /data && chmod 700 /data

WORKDIR /app/core
EXPOSE 8765
USER 10001:10001
# The server refuses a public bind unless GOLDINTEL_API_TOKEN (24+ chars) is set.
# goldintel.container: started as root anyway (e.g. Railway's RAILWAY_RUN_UID=0 for a root-owned volume), it
# hands /data to uid 10001 and drops to that user before the server starts.
CMD ["python", "-m", "goldintel.container", "serve"]
