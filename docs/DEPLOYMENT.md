# ResolveX production deployment

This document covers the V4.1 production image, runtime configuration, health
checks, migrations, backups, rollback and the operational limits of the
application. The API requires **Python 3.14**; the production image is based on
`python:3.14-slim` and installs only the hashed runtime lock in
`requirements.txt`.

## Image layout

- Application code: `/app`
- Alembic configuration and migrations: `/app/alembic.ini`, `/app/migrations`
- Private attachment storage: `/data/attachments`
- Listener: `0.0.0.0:8000`
- Runtime user: `resolvex`, UID/GID `10001`
- Container health check: `GET /api/v1/health` (liveness only)

The image does not contain `.env`, `.git`, tests, development dependencies,
local SQLite databases or the `storage/` directory. The build context is
filtered by `.dockerignore`.

Build from the repository root:

```sh
docker build --tag resolvex:4.1 .
```

The build expects the complete application, `migrations/`, `alembic.ini` and
the current hashed `requirements.txt` to be present in the build context. Build
from a reviewed revision that contains every required file; a clean checkout
that is missing untracked baseline files will not produce a runnable image.

Verify the non-root runtime and excluded files:

```sh
docker run --rm --entrypoint id resolvex:4.1 -u
docker run --rm --entrypoint sh resolvex:4.1 -c \
  'test ! -e /app/.env && test ! -e /app/.git && test -z "$(find /app -type f \( -name "*.db" -o -name "*.sqlite3" \))"'
```

The first command must print `10001`, and the second command must succeed
without printing anything.

## Required configuration

`ENVIRONMENT` has no default and must be supplied. Staging and production
require `DEBUG=False`, an explicit PostgreSQL `DATABASE_URL` and an explicit
`REDIS_URL`. The application validates these settings at import time and
refuses to start with SQLite, a missing Redis URL or a weak secret in those
environments.

| Variable | Production requirement |
| --- | --- |
| `ENVIRONMENT` | `production` (or `staging`) |
| `DEBUG` | `False` |
| `SECRET_KEY` | At least 32 characters, not a placeholder; unique per environment |
| `DATABASE_URL` | `postgresql+psycopg://...` |
| `REDIS_URL` | `redis://...` or `rediss://...` |
| `JWT_ISSUER` | Consistent across every instance; default `resolvex` |
| `JWT_AUDIENCE` | Consistent across every instance; default `resolvex-api` |
| `ALGORITHM` | `HS256`, `HS384` or `HS512` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Positive integer; default `30` |
| `ATTACHMENT_STORAGE_DIR` | Private writable path; image default `/data/attachments` |
| `ATTACHMENT_MAX_SIZE_BYTES` | Maximum 10 MiB (`10485760`) |
| `MAX_REQUEST_BODY_SIZE_BYTES` | Total JSON/form body cap; default 1 MiB |
| `LOGIN_RATE_LIMIT_*` / `REGISTER_RATE_LIMIT_*` | Positive integers; defaults are in `.env.example` |
| `HSTS_MAX_AGE_SECONDS` | Optional; set only when the API is HTTPS-only |
| `WEB_CONCURRENCY` | Uvicorn worker count; image default `2` |
| `FORWARDED_ALLOW_IPS` | Trusted proxy IPs/CIDRs; image default `127.0.0.1` |

`APP_NAME` and `APP_VERSION` are optional display values. `SECRET_KEY` and
`REDIS_URL` are treated as secrets and are masked in settings output.

Do not put secrets in the image, the repository or the Docker build context.
Use a secret manager or an environment file kept outside the repository and
readable only by the deployment operator, for example:

```sh
docker run --detach --name resolvex \
  --restart unless-stopped \
  --publish 8000:8000 \
  --env-file /etc/resolvex/resolvex.env \
  --volume resolvex-attachments:/data/attachments \
  resolvex:4.1
```

The container command expands `WEB_CONCURRENCY` and `FORWARDED_ALLOW_IPS` at
startup. It runs:

```text
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 \
  --workers "$WEB_CONCURRENCY" --proxy-headers \
  --forwarded-allow-ips "$FORWARDED_ALLOW_IPS"
```

### Environment for one-off migration jobs

Alembic imports the application settings, so a migration container must satisfy
the same strict-environment validation as the API even though migrations do not
contact Redis. Provide at least:

- `ENVIRONMENT=production` (or `staging`)
- `DEBUG=False`
- `SECRET_KEY`
- `DATABASE_URL`
- `REDIS_URL`

`ATTACHMENT_STORAGE_DIR` is not used by migrations. Do not reuse a migration
container's environment for anything other than the migration command.

## Non-root attachment storage

The image runs as UID/GID `10001`. `/data/attachments` is created and owned by
that user. An empty named volume inherits the directory ownership from the
image and works without extra steps:

```sh
docker volume create resolvex-attachments
docker run --detach --name resolvex \
  --publish 8000:8000 \
  --env-file /etc/resolvex/resolvex.env \
  --volume resolvex-attachments:/data/attachments \
  resolvex:4.1
```

For a bind mount, create the host directory with matching ownership before
starting the container:

```sh
sudo install -d -o 10001 -g 10001 -m 0750 /srv/resolvex/attachments
```

Verify the mounted volume is writable by the runtime user:

```sh
docker run --rm \
  --user 10001:10001 \
  --volume /srv/resolvex/attachments:/data/attachments \
  --entrypoint python \
  resolvex:4.1 -c \
  "from app.services.attachment_storage import AttachmentStorage; s = AttachmentStorage('/data/attachments'); s.ensure_ready(); p = s.temp_path(); p.write_bytes(b'ok'); s.discard_temp(p); print('attachment storage writable')"
```

Never run the application as root and never serve the attachment directory
directly from a web server or static mount.

## Reverse proxy and request sizes

Terminate TLS at a reverse proxy and forward traffic to the container on port
8000. Uvicorn is started with `--proxy-headers`; set `FORWARDED_ALLOW_IPS` to
the proxy address or network only. Do not use `*` on an internet-facing
service. The rewritten client address is used by the authentication rate
limiter, so an incorrect trust setting either breaks per-client limiting or
lets clients spoof addresses.

Keep the proxy body limit aligned with the application:

- `MAX_REQUEST_BODY_SIZE_BYTES` defaults to 1 MiB for JSON and form requests.
- Attachment upload routes allow `ATTACHMENT_MAX_SIZE_BYTES + 64 KiB` for
  multipart overhead. With the default 10 MiB attachment limit, the upload
  allowance is 10 MiB + 64 KiB (10,551,296 bytes).
- Set the proxy limit at or above the upload allowance. For nginx, an 11 MiB
  limit is sufficient for the default configuration:

```nginx
client_max_body_size 11m;
proxy_read_timeout 300s;
```

If the proxy limit is lower than the application limit, uploads fail at the
proxy with a generic 413 before the API can return its own response. If the
application limit is lower, the API returns 413. HSTS is opt-in and must only
be enabled when the public endpoint is HTTPS-only.

## Workers and database connection budget

`WEB_CONCURRENCY` controls the number of Uvicorn worker processes. Each worker
creates its own SQLAlchemy engine with:

- pool size: 5
- maximum overflow: 10
- maximum potential PostgreSQL connections per worker: **15**

Plan for approximately **15 database connections per worker**, plus connections
used by migration jobs, admin scripts and monitoring. For example, four workers
can use up to 60 connections. Keep PostgreSQL `max_connections` above that
total with headroom, or use a pooler that preserves the application's session
requirements. Reducing `WEB_CONCURRENCY` is the simplest way to reduce the
connection budget.

Each worker also holds a Redis client for shared rate-limit state. Worker sizing
is a trade-off between login hashing CPU, memory and the database budget; start
with two workers and increase only after measuring load and connection usage.

## Health and readiness

Both endpoints are public and require no authentication.

- `GET /api/v1/health` is the lightweight liveness endpoint. It returns 200
  whenever the process can serve HTTP and does not touch PostgreSQL or Redis.
  The Docker health check uses this endpoint.
- `GET /api/v1/ready` is the readiness endpoint. It runs a `SELECT 1` against
  the database and pings the active Redis rate-limit backend. It returns 200
  when both checks pass and 503 otherwise. The response contains only fixed
  status values such as `ok` or `unavailable`; exception details, connection
  strings and credentials are never returned.

Use liveness for container restarts and readiness for load-balancer or
orchestrator traffic admission. Do not use readiness as a liveness probe: a
temporary Redis outage should remove an instance from traffic, not restart it.
In development and test without `REDIS_URL`, the active limiter is in-memory;
production requires Redis and fails startup if Redis is unavailable.

## Migrations

Run migrations as a one-off job before rolling out a new application image.
Do not run `alembic upgrade` from every application replica. The migration
command uses the same image and overrides the container command:

```sh
docker run --rm --network resolvex \
  -e ENVIRONMENT=production \
  -e DEBUG=False \
  -e SECRET_KEY \
  -e DATABASE_URL \
  -e REDIS_URL \
  resolvex:4.1 python -m alembic upgrade head
```

`--network resolvex` must be replaced with a network on which the migration
container can reach PostgreSQL (and, because settings are validated, with a
valid `REDIS_URL` configured). `-e NAME` passes the value from the operator's
environment; do not embed secrets in the command line or image.

Before upgrading:

```sh
docker run --rm --network resolvex \
  -e ENVIRONMENT=production -e DEBUG=False \
  -e SECRET_KEY -e DATABASE_URL -e REDIS_URL \
  resolvex:4.1 python -m alembic heads
```

Exactly one revision must be marked `(head)`. After the upgrade, verify:

```sh
docker run --rm --network resolvex \
  -e ENVIRONMENT=production -e DEBUG=False \
  -e SECRET_KEY -e DATABASE_URL -e REDIS_URL \
  resolvex:4.1 python -m alembic current
```

Take a database backup before every migration. Migrations are not a substitute
for a backup, and a failed migration can leave the schema in an intermediate
state.

## Backup and restore

Back up PostgreSQL and attachment storage together. Attachment metadata lives
in PostgreSQL while the bytes live on the storage volume; restoring only one
side leaves dangling rows or orphaned files.

### PostgreSQL

Use a libpq URL (`postgresql://`, not the SQLAlchemy `postgresql+psycopg://`
form) for `pg_dump` and `pg_restore`:

```sh
pg_dump --format=custom --no-owner \
  --file=/backups/resolvex-$(date +%Y%m%dT%H%M%S).dump \
  "$PG_DATABASE_URL"
```

Store backups off the application host, encrypt them and test restores
regularly. A restore into an empty database is:

```sh
pg_restore --clean --if-exists --no-owner \
  --dbname="$PG_DATABASE_URL" /backups/resolvex.dump
```

### Attachment storage

Quiesce uploads and deletes, or take a storage snapshot consistent with the
database backup. For a volume mounted at `/srv/resolvex/attachments`:

```sh
tar --numeric-owner -C /srv/resolvex \
  -czf /backups/resolvex-attachments.tar.gz attachments
sha256sum /backups/resolvex-attachments.tar.gz
```

Restore the database and the attachment tree from the same backup point. Start
the application only after both are in place, then check readiness and verify
that a sample attachment downloads. The database stores SHA-256 checksums for
stored files; use them when investigating restore mismatches.

### Restore order

1. Stop application traffic.
2. Restore PostgreSQL into a fresh database.
3. Restore the attachment tree with matching ownership (`10001:10001` for the
   container user).
4. Start the application with the matching image version.
5. Check `/api/v1/ready`, logs and a sample attachment.

## Rollback

Prefer rolling forward with a corrective migration. If rollback is required:

1. Stop traffic and take a fresh backup.
2. Roll back the application image to the previous known-good version.
3. Only run `alembic downgrade <revision>` when that downgrade has been tested
   against a copy of the current data and the previous application version is
   compatible with the resulting schema.
4. If the schema change is destructive or the downgrade is not safe, restore
   PostgreSQL and attachment storage from the pre-deployment backup instead.

Never mix a new database schema with an old attachment layout, or an old
database with files written by a newer version. Rotating `SECRET_KEY` is not a
rollback mechanism; it invalidates all existing access tokens.

## Common operational failures

| Symptom | Likely cause and action |
| --- | --- |
| Startup fails with `Rate limiter backend is unavailable` | Redis is unreachable, credentials are wrong, or `REDIS_URL` is missing in staging/production. Check network and secret configuration. |
| `/api/v1/ready` returns 503 with `database: unavailable` | PostgreSQL is down, the URL is wrong, the pool is exhausted, or the network is blocked. Check the database and connection budget. |
| `/api/v1/ready` returns 503 with `redis: unavailable` | Redis is down or unreachable. The API fails closed for rate-limited authentication. |
| Startup rejects `SECRET_KEY` | The key is shorter than 32 characters or contains a placeholder fragment. Generate a new secret. |
| Startup rejects `DATABASE_URL` | Staging/production require an explicit PostgreSQL URL; SQLite is not supported. |
| Startup rejects `REDIS_URL` | Staging/production require an explicit `redis://` or `rediss://` URL. |
| `/docs`, `/redoc` or `/openapi.json` return 404 | Expected in production; documentation is disabled there. |
| Uploads return 413 | The proxy limit is below the attachment allowance, or the file exceeds `ATTACHMENT_MAX_SIZE_BYTES`. Align the limits. |
| `Permission denied` under `/data/attachments` | The mounted directory is not writable by UID/GID `10001`. Fix ownership or use the image's named volume. |
| PostgreSQL reports too many connections | Worker count multiplied by 15 exceeds the server budget. Reduce `WEB_CONCURRENCY` or raise `max_connections`/use a pooler. |
| Alembic reports multiple heads | The migration chain is not linear. Resolve the branch and keep exactly one head before deploying. |
| Container health check fails | The process is not listening, startup configuration is invalid, or the port is blocked. Inspect logs and `/api/v1/health`. |
| Timestamps look shifted | PostgreSQL sessions are forced to UTC. Keep clients and reports in UTC and do not override the session timezone. |

## Security notes

- The image runs as a non-root user and contains no `.env` or local database.
- `/docs`, `/redoc` and `/openapi.json` are disabled when
  `ENVIRONMENT=production`.
- Secrets are supplied at runtime. Do not bake them into images or build args.
- The attachment directory is private; do not mount it under a static web root.
- Keep `DEBUG=False` in staging and production.
- Rotate `SECRET_KEY` and Redis credentials through your secret manager, then
  restart the deployment. Rotating `SECRET_KEY` signs out all users.
