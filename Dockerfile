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
RUN mkdir -p /data

WORKDIR /app/core
EXPOSE 8765
# Runs as root so the host's mounted volume at /data is writable without extra permission setup.
# The server refuses a public bind unless GOLDINTEL_API_TOKEN (24+ chars) is set.
CMD ["python", "-m", "goldintel.cli", "serve"]
