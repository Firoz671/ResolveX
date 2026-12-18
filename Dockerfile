# syntax=docker/dockerfile:1

FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ENVIRONMENT=production \
    DEBUG=False \
    ATTACHMENT_STORAGE_DIR=/data/attachments \
    PORT=8000 \
    WEB_CONCURRENCY=2 \
    FORWARDED_ALLOW_IPS=127.0.0.1

# PORT defaults to 8000 for local Docker. Render injects its own PORT
# (10000 by default), and both the health check and the server command
# below honor it.

WORKDIR /app

RUN groupadd --gid 10001 resolvex \
    && useradd --uid 10001 --gid resolvex \
        --create-home --home-dir /home/resolvex --shell /usr/sbin/nologin resolvex \
    && mkdir -p /data/attachments \
    && chown -R resolvex:resolvex /data

# Install the existing hashed runtime lock only. Development and test
# dependencies are intentionally not part of the production image.
COPY requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.txt

# Only the application, Alembic configuration and migrations are copied.
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations
COPY app ./app

USER resolvex

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT') or '8000'; urllib.request.urlopen('http://127.0.0.1:' + port + '/api/v1/health', timeout=3)"

# The shell expands PORT, WEB_CONCURRENCY and FORWARDED_ALLOW_IPS at
# container start. PORT defaults to 8000 locally; Render supplies its own
# PORT (10000 by default) and routes traffic to it.
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers \"${WEB_CONCURRENCY:-2}\" --proxy-headers --forwarded-allow-ips \"${FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
