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
RUN mkdir -p /data

WORKDIR /app/core
EXPOSE 8765
# Runs as root so the host's mounted volume at /data is writable without extra permission setup
# (GI-110, accepted for now: the container holds nothing but this app; see docs/DEPLOYMENT.md).
# The server refuses a public bind unless GOLDINTEL_API_TOKEN (24+ chars) is set.
CMD ["python", "-m", "goldintel.cli", "serve"]
