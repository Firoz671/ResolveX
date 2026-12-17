# syntax=docker/dockerfile:1

FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ENVIRONMENT=production \
    DEBUG=False \
    ATTACHMENT_STORAGE_DIR=/data/attachments \
    WEB_CONCURRENCY=2 \
    FORWARDED_ALLOW_IPS=127.0.0.1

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
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)"

# Shell form is required so WEB_CONCURRENCY and FORWARDED_ALLOW_IPS are
# expanded from the container environment at startup.
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers \"${WEB_CONCURRENCY:-2}\" --proxy-headers --forwarded-allow-ips \"${FORWARDED_ALLOW_IPS:-127.0.0.1}\""]
