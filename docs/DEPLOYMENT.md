# ResolveX production deployment

This document covers the production image, Docker and Render deployment,
Supabase Storage attachment storage, runtime configuration, health checks,
migrations, backups, rollback and the operational limits of the application.
The API requires **Python 3.14**; the production image is based on
`python:3.14-slim` and installs only the hashed runtime lock in
`requirements.txt`.

Two attachment backends are supported:

- `local` (default): private files under `ATTACHMENT_STORAGE_DIR`, normally a
  Docker volume. Suitable for a single Docker host with a durable volume.
- `supabase`: private Supabase Storage object storage accessed through its
  S3-compatible API. Required for Render because the Render filesystem is
  ephemeral.

The guide targets a **$0/month** evaluation where possible. Free tiers are not
permanent, unlimited or guaranteed, and some providers require a payment method
before a nominally free service can be enabled. Every quota, expiration date,
payment-method requirement and overage risk called out below must be verified
against the provider's current terms before deployment. This guide does not
recommend enabling paid resources.

## Image layout

- Application code: `/app`
- Alembic configuration and migrations: `/app/alembic.ini`, `/app/migrations`
- Default local attachment storage: `/data/attachments`
- Listener: `0.0.0.0:$PORT`; image default `8000`, Render supplies `PORT`
  (default `10000`)
- Runtime user: `resolvex`, UID/GID `10001`
- Container health check: `GET /api/v1/health` (liveness only)

The image does not contain `.env`, `.git`, tests, development dependencies,
local SQLite databases, the `storage/` directory or attachment files. The build
context is filtered by `.dockerignore`, and the Dockerfile copies only
`requirements.txt`, `alembic.ini`, `migrations` and `app`.

Build from the repository root:

```sh
docker build --tag resolvex:4.1 .
```

The build expects the complete application, `migrations/`, `alembic.ini` and
the current hashed `requirements.txt` to be present in the build context. Build
from a reviewed working tree or revision that contains every required file;
`.dockerignore` excludes tests, docs, local databases, storage files, secrets
and development tooling from the context.

Verify the non-root runtime and excluded files:

```sh
docker run --rm --entrypoint id resolvex:4.1 -u
docker run --rm --entrypoint sh resolvex:4.1 -c \
  'test ! -e /app/.env && test ! -e /app/.git && test ! -d /app/tests \
   && test ! -e /app/requirements-dev.txt && test ! -e /app/storage \
   && test -z "$(find /app -type f \( -name "*.db" -o -name "*.sqlite3" \))"'
```

The first command must print `10001`, and the second command must succeed
without printing anything.

The image's `CMD` and `HEALTHCHECK` both read `PORT`:

```text
python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" \
  --workers "$WEB_CONCURRENCY" --proxy-headers \
  --forwarded-allow-ips "$FORWARDED_ALLOW_IPS"
```

`PORT` defaults to `8000` inside the image, so local Docker behavior is
unchanged. Render injects its own `PORT` (default `10000`), so do not hard-code
`8000` in a Render start command. `EXPOSE 8000` is documentation only; Render
routes to the port the process actually binds.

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
| `ATTACHMENT_STORAGE_BACKEND` | `local` (default) or `supabase` |
| `ATTACHMENT_STORAGE_DIR` | Private writable path for `local`; image default `/data/attachments` |
| `SUPABASE_STORAGE_BUCKET_NAME` | Required when `ATTACHMENT_STORAGE_BACKEND=supabase`; private bucket |
| `SUPABASE_STORAGE_ENDPOINT_URL` | Required when `ATTACHMENT_STORAGE_BACKEND=supabase`; HTTPS S3 endpoint ending in `/storage/v1/s3` |
| `SUPABASE_STORAGE_REGION` | Required when `ATTACHMENT_STORAGE_BACKEND=supabase`; project region from the Supabase dashboard |
| `SUPABASE_STORAGE_ACCESS_KEY_ID` | Required when `ATTACHMENT_STORAGE_BACKEND=supabase`; server-side S3 access key ID |
| `SUPABASE_STORAGE_SECRET_ACCESS_KEY` | Required when `ATTACHMENT_STORAGE_BACKEND=supabase`; keep secret |
| `ATTACHMENT_MAX_SIZE_BYTES` | Maximum 10 MiB (`10485760`) |
| `MAX_REQUEST_BODY_SIZE_BYTES` | Total JSON/form body cap; default 1 MiB |
| `LOGIN_RATE_LIMIT_IP_ATTEMPTS` | Positive integer; default `20` |
| `LOGIN_RATE_LIMIT_IP_WINDOW_SECONDS` | Positive integer; default `900` |
| `LOGIN_RATE_LIMIT_ACCOUNT_ATTEMPTS` | Positive integer; default `10` |
| `LOGIN_RATE_LIMIT_ACCOUNT_WINDOW_SECONDS` | Positive integer; default `900` |
| `REGISTER_RATE_LIMIT_IP_ATTEMPTS` | Positive integer; default `5` |
| `REGISTER_RATE_LIMIT_IP_WINDOW_SECONDS` | Positive integer; default `3600` |
| `HSTS_MAX_AGE_SECONDS` | Optional; set only when the API is HTTPS-only |
| `PORT` | Listener port; image default `8000`, Render supplies `10000` by default |
| `WEB_CONCURRENCY` | Uvicorn worker count; image default `2`, use `1` on Render Free |
| `FORWARDED_ALLOW_IPS` | Trusted proxy IPs/CIDRs; image default `127.0.0.1` |

`APP_NAME` and `APP_VERSION` are optional display values. `SECRET_KEY`,
`REDIS_URL`, `SUPABASE_STORAGE_ACCESS_KEY_ID` and
`SUPABASE_STORAGE_SECRET_ACCESS_KEY` are treated as secrets and are masked in
settings output. `SUPABASE_STORAGE_BUCKET_NAME`,
`SUPABASE_STORAGE_ENDPOINT_URL` and `SUPABASE_STORAGE_REGION` are identifiers,
not secrets, but should still not be exposed unnecessarily.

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

To exercise a non-default port locally:

```sh
docker run --detach --name resolvex-port-test \
  --publish 10000:10000 \
  --env PORT=10000 \
  --env-file /etc/resolvex/resolvex.env \
  resolvex:4.1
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

`ATTACHMENT_STORAGE_DIR`, `ATTACHMENT_STORAGE_BACKEND` and the Supabase Storage
settings are not used by migrations. If the migration environment sets
`ATTACHMENT_STORAGE_BACKEND=supabase`, the required Supabase values must still
be present because settings validation runs at import time. Do not reuse a
migration container's environment for anything other than the migration
command.

## Attachment storage backends

### Local backend

The local backend writes server-generated keys under
`ATTACHMENT_STORAGE_DIR` (`public/xx/yy/<uuid>` and
`internal/xx/yy/<uuid>`) and uses a private `.tmp` directory for upload
staging. The image runs as UID/GID `10001`; an empty named volume inherits the
directory ownership from the image:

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

The local backend is **not durable on Render**. A Render service has an
ephemeral filesystem; files disappear on every deploy, restart and free-tier
spin-down while database rows remain. Use `ATTACHMENT_STORAGE_BACKEND=supabase`
on Render.

### Supabase backend

The Supabase backend stores the same key layout in a private Supabase Storage
bucket. Uploads are validated into a short-lived private `.part` file in the
container's temporary directory, then sent with `PutObject`; downloads are
streamed through the authenticated API using `GetObject`. The bucket is never
used as a public file host, and the application does not generate public,
signed or presigned URLs or send object ACLs.

The client uses the Supabase S3-compatible endpoint with path-style addressing,
the configured project region, Signature Version 4, bounded connect/read
timeouts and retries, and boto3 `when_required` request-checksum and
response-checksum settings. Supabase's S3 protocol does not implement every
optional S3 feature, so the application relies only on `PutObject`,
`GetObject`, `DeleteObject` and `HeadObject`.

When `ATTACHMENT_STORAGE_BACKEND=supabase`, the application validates all five
required Supabase settings at startup but does **not** contact Supabase until
the first attachment operation. A wrong bucket, invalid or revoked key, paused
project or network failure is therefore not detected by `/api/v1/ready`; use
the staging smoke test in this guide before trusting a deployment. A client
initialization failure returns a generic HTTP 500 (`Attachment storage is
unavailable`) without exposing credentials or SDK details.

## Supabase Storage deployment

### Cost, quotas and plan prerequisites

As of December 2026, Supabase documents a Free plan that includes **1 GB** of
file storage, **5 GB** of egress and **5 GB** of cached egress per month, a
**50 MB** maximum upload size, and at most **two active projects**. Free
projects are paused after **one week of inactivity**, and the Free plan does
**not** include managed database backups or daily backups. Verify the current
Supabase pricing, fair-use terms and project-pause behavior before deployment;
quotas and limits can change.

The application's 10 MiB attachment limit is below Supabase's Free upload
limit, but storage and egress remain bounded. Stored objects, backup copies
and other project usage count toward the storage allowance, and downloads plus
API traffic count toward egress and cached egress. Do not treat the Free
allowance as unlimited, permanent or a backup/durability guarantee. If the
allowance is exhausted or the project is paused, attachment operations fail
with the application's generic error; this guide does not recommend enabling
paid storage or upgrading plans.

### Create a private bucket

1. Create or select the Supabase project that will host attachment storage.
   Its region must match `SUPABASE_STORAGE_REGION`; for example
   `ap-northeast-1` for Tokyo. ResolveX continues to use its own
   `DATABASE_URL` rather than the Supabase project database.
2. In the Supabase dashboard, open **Storage > Buckets** and create a private
   bucket named `ticket-attachments` (or another private bucket you configure).
3. Leave the bucket **Private**. Do not toggle public bucket access.
4. Do not add storage policies or bucket policies that expose ResolveX objects
   to anonymous or browser clients. All ResolveX access is server-side through
   the S3 API and the authenticated application API.
5. Do not configure public object URLs, signed URL distribution or browser
   uploads for the bucket.

Supabase private buckets are the required configuration. A public bucket skips
Storage access controls for downloads, which would bypass ResolveX ticket
authorization and visibility checks. Do not enable public access just to test
privacy.

### Create server-side S3 access keys

1. In the Supabase dashboard for the project, open the Storage S3 settings or
   S3 configuration page (the exact menu label varies by dashboard version).
2. Copy the S3 **endpoint** and **region** shown there. The hosted S3 endpoint
   uses the direct storage hostname:
   `https://<project-ref>.storage.supabase.co/storage/v1/s3`.
3. Create or copy the S3 **Access Key ID** and **Secret Access Key**. These are
   generated server-side S3 credentials; Supabase may show the secret only once.
4. Store both values in a secret manager or protected deployment settings.
   Never commit them, paste them into a ticket, or include them in build
   arguments, logs, screenshots or frontend code.

Supabase S3 access keys provide full access to all S3 operations across all
buckets in the project and bypass RLS policies. They are not bucket-scoped.
Treat them as project-wide storage credentials: keep them server-side only,
prefer a dedicated Supabase project for ResolveX where possible, and use a
separate Supabase project, bucket and key pair for staging. Never point staging
at the production bucket or reuse production keys.

The application uses `PutObject`, `GetObject`, `DeleteObject` and `HeadObject`.
Migration and backup procedures also list objects.

### Configure the application

Set the following variables in the deployment environment:

```dotenv
ATTACHMENT_STORAGE_BACKEND=supabase
SUPABASE_STORAGE_BUCKET_NAME=ticket-attachments
SUPABASE_STORAGE_ENDPOINT_URL=https://<project-ref>.storage.supabase.co/storage/v1/s3
SUPABASE_STORAGE_REGION=<project-region>
SUPABASE_STORAGE_ACCESS_KEY_ID=<s3-access-key-id>
SUPABASE_STORAGE_SECRET_ACCESS_KEY=<s3-secret-access-key>
```

Use the exact endpoint and region from the project's Supabase S3 settings. The
hosted endpoint must be the direct storage hostname
(`https://<project-ref>.storage.supabase.co/storage/v1/s3`), not the general
`https://<project-ref>.supabase.co` API hostname. All five values are required
when `ATTACHMENT_STORAGE_BACKEND=supabase`. `SUPABASE_STORAGE_ENDPOINT_URL`
must:

- use `https://` (plain HTTP is rejected);
- include a valid hostname;
- not include a username, password, query string or fragment;
- point at `/storage/v1/s3`; a trailing slash is accepted and normalized away;
- not include the bucket name or an arbitrary path.

`SUPABASE_STORAGE_BUCKET_NAME` identifies the private bucket separately, and
`SUPABASE_STORAGE_REGION` must be the project region shown in the dashboard.
The application configures the S3 client for path-style addressing and uses
`when_required` checksum settings for compatibility with Supabase's S3 API.
No endpoint or region is derived implicitly.

`ATTACHMENT_STORAGE_DIR` is ignored when the backend is `supabase`, so the
image's `/data/attachments` path is not used for Supabase objects and does not
need a persistent disk. Missing required Supabase settings fail startup with a
message naming the missing variables, never their values.

The Supabase client is created lazily on the first attachment request and
cached for the process lifetime. Changing the bucket, region, endpoint or
credentials therefore requires a process restart or redeploy; editing the
environment of an already-running process has no effect. Invalid credentials,
a missing bucket, a paused project or network failures fail at the first
attachment operation with a generic HTTP 500 response.

### HTTPS and credential handling

- All Supabase Storage calls use HTTPS. The application rejects an endpoint
  that is not HTTPS and uses the normal system certificate trust store. Do not
  disable TLS verification or route storage traffic through a
  TLS-terminating proxy with an untrusted certificate.
- Keep `SUPABASE_STORAGE_SECRET_ACCESS_KEY` and
  `SUPABASE_STORAGE_ACCESS_KEY_ID` in a secret manager or protected deployment
  environment. Restrict who can view or edit the deployment environment.
- On Render, environment variables are also injected as Docker build arguments.
  The supplied Dockerfile has no `ARG` or secret `ENV` instructions, so these
  values are not copied into the image. Never add secret `ARG` or `ENV`
  instructions to the Dockerfile.
- Do not log request headers, environment dumps or SDK exception messages. The
  application masks `SecretStr` settings and logs only the operation name,
  exception type name and, when available, an HTTP status code for storage
  failures; operator tooling must not defeat that masking.
- Do not put Supabase credentials in a URL, a query string, a Docker
  `--build-arg`, a CI log or a repository secret that is exposed to pull
  requests.

### Private bucket expectations

The bucket must remain private. Specifically:

- Do not make the bucket public.
- Do not add public storage policies or RLS policies that grant anonymous
  access to ResolveX objects.
- Do not generate, sign or distribute public or presigned URLs for attachment
  objects. Downloads must go through the authenticated ResolveX API, which
  enforces ticket visibility and returns `Cache-Control: private, no-store`.
- Do not expose Supabase Storage credentials, bucket names, object keys or
  storage endpoint URLs in client applications, logs, analytics or error
  messages.
- Do not configure public CORS or browser uploads. All Supabase Storage access
  is server-side.
- Do not use object ACLs or `x-amz-acl`; Supabase's S3 API does not implement
  them, and the application never sends them. Do not rely on SSE-C, SSE-KMS,
  object lock, object tagging or `Content-MD5` options, which the application
  does not use and Supabase's S3 compatibility matrix may not support.
- Supabase S3 does not provide object-versioning semantics for these
  operations. Deletes are permanent unless object versioning is enabled
  separately through the client libraries, so do not rely on S3 versioning as
  a backup mechanism.

To verify privacy, use the Supabase dashboard: the bucket must be **Private**,
no public bucket policy or anonymous storage policy may expose it, and a
request to the bucket or S3 endpoint without valid credentials should be
rejected. Do not make the bucket public just to test it.

### Credential rotation

Rotate Supabase S3 credentials without changing object keys or database rows:

1. In the Supabase dashboard, create a new S3 access key pair for the same
   project and keep the old key valid during the overlap.
2. Update `SUPABASE_STORAGE_ACCESS_KEY_ID` and
   `SUPABASE_STORAGE_SECRET_ACCESS_KEY` in the deployment environment and
   trigger a redeploy or restart. A running worker will not pick up the new
   values without a restart.
3. Verify an upload, a download and a delete through the API, and confirm the
   object appears and disappears in the bucket.
4. Revoke or delete the old S3 access key pair in Supabase.
5. If a key is exposed, revoke it immediately instead of waiting for the
   overlap; expect brief attachment failures while instances restart.

Do not rotate by deleting the old key first. Do not treat a bucket-name or
project change as a credential rotation; moving to a different bucket or
project requires copying objects and is a data migration. Because a Supabase
S3 key pair grants full access to all buckets in the project, rotate it if
anyone with access to the deployment environment changes.

### Backup, consistency and recovery

Attachment metadata lives in PostgreSQL while bytes live in Supabase Storage.
A backup is only useful if the database and objects come from the same point
in time. Restoring only one side leaves dangling rows or orphaned objects.

The application writes the object before committing the database row. If the
database commit fails, it makes a best-effort attempt to delete the object. If
that cleanup also fails, the object is orphaned. Deletion commits the database
removal first and then deletes the object; if the object delete fails, the
object is again orphaned. Normal operation should not leave database rows
without objects, but external deletion, a bad restore or a failed migration can
do so. Treat missing objects as a restore incident, not as a reason to delete
database rows.

#### Backup procedure

1. Quiesce writes. Stop the web service, suspend it, or block upload and delete
   requests at the proxy. Wait for in-flight requests to finish. A bucket copy
   is not an atomic snapshot, so a maintenance window is the simplest way to
   keep the database and objects aligned.
2. Take a PostgreSQL custom-format dump. The examples use `PG_DATABASE_URL`,
   set to the libpq form (`postgresql://...`, not the SQLAlchemy
   `postgresql+psycopg://...` form) of the database URL.
3. Copy objects to a separate private backup bucket or provider. Use `copy`
   into a dated prefix for a point-in-time snapshot; `sync` is a mirror and
   will propagate source deletions.
4. Verify the copy and record the database dump timestamp, object-prefix
   timestamp and source bucket name.
5. Encrypt backups and store them off the application host. Test restores
   regularly. Free Supabase projects have no managed backups, and Free Render
   Postgres has no managed backups either, so these external dumps and object
   copies are mandatory on the free plans.

A second bucket in the same Supabase project is not an independent copy from a
quota point of view: both copies count against the project's Free storage
allowance, and copying/downloading objects can consume egress. If the Free
allowance cannot hold both copies and the required churn, store the encrypted
backup outside Supabase under a separate provider's terms instead; do not
assume unlimited or guaranteed free storage.

For example, dump the database with:

```sh
pg_dump --format=custom --no-owner \
  --file=/backups/resolvex-$(date +%Y%m%dT%H%M%S).dump \
  "$PG_DATABASE_URL"
```

Configure separate rclone remotes for the source and backup buckets, using the
matching Access Key ID, Secret Access Key, endpoint and region. Use a separate
Supabase project and key pair for the backup bucket where possible. Do not
reuse production keys for an unrelated provider. Set path-style addressing and
ListObjects V2 to avoid Supabase listing-pagination errors:

```toml
[supabaseprod]
type = s3
provider = Other
env_auth = false
access_key_id = <production-s3-access-key-id>
secret_access_key = <production-s3-secret-access-key>
endpoint = https://<project-ref>.storage.supabase.co/storage/v1/s3
region = <project-region>
force_path_style = true
no_check_bucket = true
list_version = 2

[supabasebackup]
type = s3
provider = Other
env_auth = false
access_key_id = <backup-s3-access-key-id>
secret_access_key = <backup-s3-secret-access-key>
endpoint = https://<backup-project-ref>.storage.supabase.co/storage/v1/s3
region = <backup-project-region>
force_path_style = true
no_check_bucket = true
list_version = 2
```

```sh
rclone copy "supabaseprod:resolvex-attachments-prod" \
  "supabasebackup:resolvex-attachments-backup/$(date -u +%Y%m%dT%H%M%SZ)" \
  --checksum --immutable
rclone check "supabaseprod:resolvex-attachments-prod" \
  "supabasebackup:resolvex-attachments-backup/<timestamp>" \
  --checksum
```

Do not configure canned ACLs in rclone; Supabase's S3 API does not implement
ACL headers. Bucket privacy depends on keeping the bucket Private and
restricting S3 access keys. If the backup bucket is in another Supabase
project or a different provider, use that provider's endpoint and credentials;
verify its quota terms separately.

#### Restore order

1. Stop application traffic.
2. Restore PostgreSQL into a fresh database from the chosen dump.
3. Restore the matching object set into the target bucket. If the backup uses
   a dated prefix, copy the **contents** of that prefix to the bucket root so
   the original keys are restored exactly.
4. Verify object counts and checksums against the restored database.
5. Start the application with the matching image version and Supabase
   settings.
6. Check `/api/v1/ready`, inspect logs and download a sample public and
   internal attachment.

For example, restore the object set with:

```sh
rclone copy "supabasebackup:resolvex-attachments-backup/<timestamp>" \
  "supabaseprod:resolvex-attachments-prod" --checksum
```

Never start the application against a restored database whose objects have not
also been restored. If the database is older than the object set, extra objects
are orphans; if the object set is older than the database, referenced objects
are missing and downloads fail.

#### Reconciliation

Export the database keys and checksums:

```sh
psql -At -F $'\t' "$PG_DATABASE_URL" -c "
  SELECT storage_key, checksum_sha256 FROM ticket_attachments
  UNION ALL
  SELECT storage_key, checksum_sha256 FROM ticket_internal_note_attachments
  ORDER BY 1" > /tmp/resolvex-attachment-checksums.tsv
```

List the bucket keys and compare:

```sh
rclone lsf -R --files-only --s3-list-version 2 \
  "supabaseprod:resolvex-attachments-prod" \
  | sort > /tmp/resolvex-bucket-keys.txt
cut -f1 /tmp/resolvex-attachment-checksums.tsv \
  | sort > /tmp/resolvex-db-keys.txt
comm -23 /tmp/resolvex-db-keys.txt /tmp/resolvex-bucket-keys.txt  # missing objects
comm -13 /tmp/resolvex-db-keys.txt /tmp/resolvex-bucket-keys.txt  # orphan objects
```

A full checksum check downloads each object and compares its SHA-256 digest
with the database. Supabase's ETag is not the application's SHA-256 checksum,
so do not compare the ETag to `checksum_sha256`:

```sh
while IFS=$'\t' read -r key expected; do
  actual="$(rclone cat "supabaseprod:resolvex-attachments-prod/$key" | sha256sum | cut -d' ' -f1)"
  if [ "$actual" != "$expected" ]; then
    echo "MISMATCH $key"
  fi
done < /tmp/resolvex-attachment-checksums.tsv
```

For a large bucket, verify a representative sample first and schedule a full
verification. Do not delete orphan objects until you have confirmed they are
not referenced, have a backup and have recorded the list. Deleting a missing
database row to "fix" a missing object destroys metadata and is not a recovery
procedure.

Do not configure Supabase bucket lifecycle rules or expiration policies that
delete or transition the ResolveX prefixes. The application does not create
temporary objects in the bucket, and an unexpected lifecycle rule can delete
live attachments. Supabase S3 does not provide object-versioning semantics for
these operations, so external backups are the recovery mechanism.

### Migrating local attachments to Supabase Storage

The local and Supabase backends use identical object keys
(`public/xx/yy/<uuid>` and `internal/xx/yy/<uuid>`). Migration therefore copies
bytes without renaming keys and without changing database rows. The database's
SHA-256 checksums remain valid because the bytes are not modified.

Before the maintenance window:

- Inventory the attachment count and total size. Confirm the Supabase Free
  storage, egress and cached-egress allowances can hold the objects plus any
  backup copy.
- Back up PostgreSQL and the local attachment tree.
- Rehearse the procedure against a private staging project and bucket.
- Confirm the Supabase bucket is private and that the S3 key pair is kept
  server-side.
- Confirm the local tree contains only `public/` and `internal/` plus the
  private `.tmp/` staging directory. Never copy `.tmp/`.

During the maintenance window:

1. Stop writes. Stop the application or block upload and delete requests, and
   wait for in-flight requests to complete.
2. Take a fresh PostgreSQL dump and a fresh local storage backup.
3. Export the referenced keys from the database.
4. Copy only those keys to Supabase. `rclone copy` preserves relative paths, so
   the keys remain unchanged. `--checksum` verifies content during transfer.
5. Verify before switching traffic:
   - every database key exists in the local tree and in Supabase;
   - Supabase has no unexpected objects under the ResolveX prefixes (record and
     review any extras before deleting anything);
   - SHA-256 matches the database for every copied object.
6. Set `ATTACHMENT_STORAGE_BACKEND=supabase` and the five Supabase settings,
   then restart or redeploy. Keep the local storage tree read-only and intact.
7. Run a post-cutover smoke test on a disposable test ticket: upload, download
   and delete both a public attachment and an internal-note attachment; verify
   the objects appear under the expected prefixes and disappear on delete.
8. Resume traffic.

The export and copy steps are:

```sh
psql "$PG_DATABASE_URL" -Atc "
  SELECT storage_key FROM ticket_attachments
  UNION ALL
  SELECT storage_key FROM ticket_internal_note_attachments" \
  | sort -u > /tmp/resolvex-attachment-keys.txt

rclone copy /data/attachments "supabaseprod:resolvex-attachments-prod" \
  --files-from /tmp/resolvex-attachment-keys.txt \
  --checksum --transfers 4 --checkers 8 --s3-list-version 2
```

If the local storage is a Docker named volume, mount it read-only into a
temporary rclone container rather than copying it onto the host:

```sh
docker run --rm -it \
  --volume resolvex-attachments:/data/attachments:ro \
  --volume "$HOME/.config/rclone:/root/.config/rclone:ro" \
  --volume /tmp/resolvex-attachment-keys.txt:/tmp/resolvex-attachment-keys.txt:ro \
  rclone/rclone copy /data/attachments "supabaseprod:resolvex-attachments-prod" \
  --files-from /tmp/resolvex-attachment-keys.txt --checksum --s3-list-version 2
```

The `--files-from` path must be readable inside the container, as shown by the
last volume mount.

After cutover, new uploads go only to Supabase. The local copy becomes a
historical snapshot. Do not delete it until the Supabase backup has been
verified and retained for the required period.

### Rollback limitations after new Supabase writes

Before any new Supabase write, rollback is simple: set
`ATTACHMENT_STORAGE_BACKEND=local`, keep the local tree in place, and restart.
The local copy is unchanged, and no database rows were added or removed.

After new Supabase writes, a backend switch is **not** a complete rollback:

- New uploads exist only in Supabase. Database rows point at keys that are
  absent from the local tree, so downloads fail if the application is switched
  back to `local` without a reverse copy.
- Deletes performed in Supabase do not remove the old local files. Switching
  back to `local` leaves unreferenced files, which are orphans but not data
  loss.
- Restoring a pre-cutover database while keeping the Supabase bucket removes
  the metadata for new uploads and turns those objects into orphans. Restoring
  an old object set while keeping a newer database creates missing objects.
- Render's dashboard rollback reuses the target deploy's build artifact,
  Docker command and environment values for that rollback only, and disables
  autodeploys; it does not roll back PostgreSQL or Supabase Storage. Render's
  free plan can roll back only to the two most recent previous deploys.

To roll back after new writes, choose one of these two procedures:

1. **Reverse sync then switch back:** stop writes, copy every key referenced by
   the current database from Supabase to the local tree, verify checksums,
   then switch to `local` and restart. Keep the Supabase bucket read-only until
   the rollback is confirmed. Ensure the local tree is owned by UID/GID
   `10001` for the container user.
2. **Restore a matched backup:** stop writes, restore PostgreSQL and the
   object set from the same pre-cutover backup, then start the previous image.
   This discards all post-cutover writes; record and communicate that loss.

Never mix a database from one point in time with an object set from another
without running the reconciliation procedure. Rotating `SECRET_KEY` is not a
rollback mechanism; it invalidates all existing access tokens.

### Safe staging smoke test

Use a dedicated private staging Supabase project, staging bucket and staging
S3 key pair, plus a staging database and Redis. Do not use production data or
production credentials. Supabase Free permits at most two active projects, and
a staging project counts against that limit and can pause after one week of
inactivity. Render Free allows only one free Postgres and one free Key Value
instance per workspace, so a Render-hosted staging service cannot have separate
free data stores from a Render-hosted production service in the same workspace.
Run this smoke test on a local Docker host, in a second Render workspace (also
subject to Free limits), or while the single free database is still disposable;
never point staging at the production Supabase project, bucket or keys.

1. Create a private staging bucket such as `resolvex-attachments-staging` and a
   separate staging S3 key pair. Leave all public access disabled. Configure a
   local rclone remote named `supabasestaging` for the staging bucket's
   endpoint, region and keys, with `provider = Other`, `force_path_style =
   true`, `no_check_bucket = true` and `list_version = 2`, following the
   production remote pattern above.
2. Configure a staging deployment with `ENVIRONMENT=staging`, `DEBUG=False`,
   staging `DATABASE_URL` and `REDIS_URL`, `ATTACHMENT_STORAGE_BACKEND=supabase`,
   the five staging Supabase settings, `WEB_CONCURRENCY=1` and
   `FORWARDED_ALLOW_IPS=*` on Render.
3. Deploy or restart. Confirm `GET /api/v1/health` returns 200 and
   `GET /api/v1/ready` returns 200. Remember that readiness does not test
   Supabase Storage.
4. Create a test ticket and upload a small allowed file (for example a PDF or
   PNG) through the public attachment endpoint. Confirm:
   - the upload returns 201;
   - the response contains no bucket name, object key, endpoint or credential;
   - `rclone lsf -R --files-only --s3-list-version 2
     supabasestaging:resolvex-attachments-staging` shows a
     `public/xx/yy/<uuid>` key;
   - downloading through the API returns the original bytes and the private
     `Cache-Control: private, no-store` and `X-Content-Type-Options: nosniff`
     headers;
   - the downloaded SHA-256 matches the database `checksum_sha256`.
5. Create an internal note as staff, upload an internal attachment and confirm
   the object is under `internal/` and that a customer cannot list or download
   it.
6. Restart or redeploy the staging service, then download both existing
   attachments again and confirm the bytes and checksums still match. This
   proves the objects survive an ephemeral Render filesystem cycle and that a
   new instance can read them from Supabase.
7. Delete both attachments through the API. Confirm the database rows are gone
   and the corresponding objects are gone from the bucket.
8. Inspect logs for credentials, bucket names, object keys and SDK exception
   details. The application logs only the operation name, exception type name
   and, when available, the HTTP status code for storage failures.
9. If this is a disposable staging database, remove or reset the test ticket,
   note and related rows with your normal staging cleanup procedure. Keep the
   staging bucket private even after the test.

This procedure uses a small number of requests, a little storage and a little
egress. Deleted test objects stop counting toward storage when removed, but
verify current Free-plan quotas, pause behavior and any payment-method terms
before running it.

## Render deployment

Render Free can host this image as a Docker web service, but Render explicitly
states that free instances are not for production applications. The free
Postgres database expires, the free Key Value instance is in-memory, the web
service spins down and the filesystem is ephemeral. Use the free path for
evaluation or staging only. If those limits are unacceptable, stop and
reassess; this guide does not recommend enabling paid resources.

### Service configuration

1. Create a new **Web Service** from the repository.
2. Set **Language** to **Docker**.
3. Leave the **Dockerfile Path** at its default (`./Dockerfile`) and the root
   directory at the repository root.
4. Render does not expose a customizable build command for Docker services;
   the image is built by the Dockerfile.
5. Leave the **Docker Command** field under **Advanced** empty so the image's
   `CMD` runs. If you must set a Docker command, use the image's command from
   [Bind to Render's PORT](#bind-to-renders-port); do not hard-code port `8000`.
6. Choose the **Free** instance type (0.1 CPU, 512 MB RAM).
7. Choose the same region as the Postgres and Key Value instances.
8. Set the health check path to `/api/v1/health`.
9. Do not attach a persistent disk. Free services cannot use one, and the
   Supabase backend does not need it.

### Bind to Render's PORT

Render sets `PORT` for every web service (default `10000`) and forwards
requests to that port on `0.0.0.0`. The image's `CMD` uses
`${PORT:-8000}`, and its `HEALTHCHECK` reads `PORT`, so no Render-specific
start command is required. If a custom Docker command is required, it must be
equivalent to:

```text
python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" \
  --workers "$WEB_CONCURRENCY" --proxy-headers \
  --forwarded-allow-ips "$FORWARDED_ALLOW_IPS"
```

Do not:

- replace `${PORT}` with `8000` in the Render start command;
- set `PORT` to a value that conflicts with Render's routing unless you also
  update the service's port configuration;
- use Render's reserved ports `18012`, `18013` or `19099`.

The image still defaults to `8000` for local Docker. `EXPOSE 8000` does not
override Render's `PORT`; it is image metadata.

### Environment variables

Set these in the Render service's **Environment** page. Use the **Save and
deploy** option so the new values are applied; a plain save does not restart
the running instance.

| Variable | Render value |
| --- | --- |
| `ENVIRONMENT` | `production` for a live service; `staging` for a smoke test |
| `DEBUG` | `False` |
| `SECRET_KEY` | Generated, at least 32 characters, unique to this deployment |
| `DATABASE_URL` | Render Postgres internal URL, converted to `postgresql+psycopg://...` |
| `REDIS_URL` | Render Key Value internal URL (`redis://...` or `rediss://...`) |
| `JWT_ISSUER` / `JWT_AUDIENCE` | Keep consistent across instances; defaults are `resolvex` / `resolvex-api` |
| `ATTACHMENT_STORAGE_BACKEND` | `supabase` |
| `SUPABASE_STORAGE_BUCKET_NAME` | Private Supabase Storage bucket name (`ticket-attachments`) |
| `SUPABASE_STORAGE_ENDPOINT_URL` | `https://<project-ref>.storage.supabase.co/storage/v1/s3` |
| `SUPABASE_STORAGE_REGION` | Supabase project region (for example `ap-northeast-1`) |
| `SUPABASE_STORAGE_ACCESS_KEY_ID` | Server-side Supabase S3 access key ID |
| `SUPABASE_STORAGE_SECRET_ACCESS_KEY` | Server-side Supabase S3 secret access key |
| `ATTACHMENT_MAX_SIZE_BYTES` | `10485760` (default maximum) |
| `MAX_REQUEST_BODY_SIZE_BYTES` | `1048576` (default) |
| `WEB_CONCURRENCY` | `1` for the free 512 MB instance unless you have verified more |
| `FORWARDED_ALLOW_IPS` | `*` on Render; see the warning below |
| `HSTS_MAX_AGE_SECONDS` | Optional; only when the public endpoint is HTTPS-only |

Render sets `PORT` itself; do not add it unless you have a specific reason.
`ATTACHMENT_STORAGE_DIR` is not needed with Supabase Storage; the image's
`/data/attachments` path is ephemeral and unused.

Render Postgres and Key Value connection URLs are available from their
**Connect** menus. Use the **internal** URLs for the web service; they are
lower-latency and stay on Render's private network. Convert the PostgreSQL
scheme for SQLAlchemy:

```text
postgresql://USER:PASSWORD@INTERNAL_HOST:PORT/DATABASE
  -> postgresql+psycopg://USER:PASSWORD@INTERNAL_HOST:PORT/DATABASE
```

Render's internal PostgreSQL connections optionally support TLS with
self-signed certificates; `sslmode=require` is supported, while
`sslmode=verify-ca` and `sslmode=verify-full` are not. External connections
always use Render-managed TLS and reject `sslmode=disable`; use
`sslmode=require` for external migration jobs.

`FORWARDED_ALLOW_IPS=*` is appropriate on Render because Render terminates TLS
and forwards all public traffic to the container, and the container port is not
directly reachable from the internet. It tells Uvicorn to trust
`X-Forwarded-For` from Render's proxy, which the application needs for
per-client authentication rate limiting. Do **not** use `*` when the same
image is exposed directly or behind a proxy with untrusted direct access; use
the proxy's addresses or network instead. Render's native Python runtime sets
this variable to `*` by default, but the Docker runtime does not, so set it
explicitly.

### PostgreSQL and Redis requirements

- **PostgreSQL 17** is the version used by CI. Choose PostgreSQL 17 when
  creating the Render database if it is offered; verify compatibility before
  selecting a newer major version.
- The free Postgres plan currently provides a single 1 GB database, one free
  database per workspace, no managed backups, no managed connection pooling
  and a **30-day lifetime**. After 30 days the database is inaccessible; a
  14-day grace period allows an upgrade, after which Render deletes the
  database and its data. A $0/month Render deployment is therefore not a
  durable production database. Export data before expiration and verify the
  current terms.
- The free Key Value plan is in-memory only, limited to one instance per
  workspace, and loses data on restart or maintenance. The application uses it
  for shared rate-limit state, so losing counters is tolerable, but an
  unavailable Key Value instance makes application startup fail and readiness
  return 503.
- Keep the web service, Postgres and Key Value in the same region. Free web
  services can send private-network requests to data stores in the same region,
  but cannot receive private-network traffic.
- Each Uvicorn worker can use up to 15 PostgreSQL connections (pool size 5 plus
  overflow 10). With `WEB_CONCURRENCY=1`, plan for about 15 connections plus
  migration and monitoring sessions. Verify the current free Postgres
  connection limit before increasing the worker count.
- Redis is required in staging and production; startup pings it and fails if it
  is unavailable. Runtime Redis failures make authentication rate limiting fail
  closed with a generic 503.

### Free-service behavior and caveats

Verify all of these against Render's current free-tier documentation before
deployment:

- **Spin-down:** a free web service spins down after 15 minutes without inbound
  traffic. The next request can take about a minute while it starts. Clients
  should retry; health checks are not a substitute for user traffic.
- **Ephemeral filesystem:** every deploy, restart and spin-down discards local
  files. Use Supabase Storage for attachments. A local backend would leave
  database rows pointing at missing files.
- **Supabase Free plan limits:** Supabase documents 1 GB of file storage, 5 GB
  of egress plus 5 GB of cached egress per month, a 50 MB per-upload limit and
  at most two active projects on the Free plan. Free projects pause after one
  week of inactivity and have no managed database backups. Verify the current
  Supabase plan terms; do not assume storage or bandwidth is unlimited.
- **Resources:** 0.1 CPU and 512 MB RAM. One Uvicorn worker is the safe
  starting point. Argon2 login hashing is CPU-intensive and may be slow on this
  plan. Monitor memory and do not run load tests against the free instance.
- **Instance hours:** Render grants 750 free instance hours per workspace per
  month. A single always-running service uses most of that. When the hours are
  exhausted, all free web services in the workspace are suspended until the
  next month; unused hours do not roll over.
- **Bandwidth:** the Hobby workspace includes 5 GB of outbound bandwidth per
  month at the time of writing. Attachment uploads to Supabase Storage and API
  responses (including downloads) count as outbound traffic. Overages are
  billed if a payment method is attached; otherwise Render suspends free
  services for the remainder of the month. Verify the current included amount
  and rates.
- **Service-initiated traffic:** Render may suspend a free service that makes
  an uncommonly high volume of requests to external services, including object
  storage. Attachment-heavy workloads are a poor fit for the free plan.
- **Unsupported features:** free web services cannot run one-off jobs, use
  shell access, use pre-deploy commands, attach persistent disks, scale beyond
  one instance or receive private-network traffic. Plan migrations and
  backups accordingly.
- **Restarts:** Render may restart or perform maintenance on free services and
  free data stores at any time.
- **Not for production:** Render's free documentation explicitly says free
  instances should not be used for production applications. Treat this path as
  evaluation or staging.

### Migrations on Render Free

Free services cannot use a pre-deploy command, one-off jobs or shell access, so
run Alembic from a trusted workstation or CI job that can reach the Render
Postgres **external** URL:

```sh
export ENVIRONMENT=production
export DEBUG=False
export SECRET_KEY="<existing deployment secret>"
export DATABASE_URL="postgresql+psycopg://USER:PASSWORD@EXTERNAL_HOST:PORT/DATABASE?sslmode=require"
export REDIS_URL="<the deployment's Redis URL>"
python -m alembic heads
python -m alembic upgrade head
python -m alembic current
```

Alembic imports the settings but does not contact Redis, so `REDIS_URL` only
needs to be a valid `redis://` or `rediss://` URL. Use the deployment's real
value where possible; do not invent a production credential. `DATABASE_URL`
must be the external URL converted to the SQLAlchemy `postgresql+psycopg://`
form. Exactly one revision must be marked `(head)` before upgrading.

Do not run `alembic upgrade head` from the container's start command. Render
starts a new instance while the old one may still be running, and repeated
starts or overlapping deploys can race. Do not run migrations from every
application instance. Take an external `pg_dump` before every migration;
Render Free Postgres has no managed backups.

If you later use a plan that supports a pre-deploy command, the command can run
`python -m alembic upgrade head` in the same image. This guide does not
recommend upgrading to a paid plan.

### Render deployment sequence

1. Complete the Supabase staging smoke test with a separate staging project,
   private staging bucket and staging S3 key pair as described above. Never use
   the production bucket or production keys for the test.
2. Create a separate private production Supabase bucket and S3 access key pair.
   Keep the staging and production Supabase settings distinct. Remember that
   all S3 keys for a project grant access to all buckets in that project, so a
   separate project is the isolated option.
3. Create the Render Postgres database and Key Value instance in the same
   region. Record their internal URLs. Remember that the free Postgres 30-day
   lifetime starts when the database is created.
4. Create the Docker web service on the Free plan with the health check path
   `/api/v1/health` and no persistent disk.
5. Add the production environment variables from the table above. Use
   `ENVIRONMENT=production`, `WEB_CONCURRENCY=1` and `FORWARDED_ALLOW_IPS=*`.
   Keep secrets out of the repository.
6. Run migrations from a trusted workstation against the Postgres external URL
   before sending production traffic. On a fresh deployment, run
   `python -m app.provision_accounts` from an interactive TTY against the same
   database after migrations to create the initial Admin and Agent accounts.
7. Deploy the service. Watch the build and runtime logs. Confirm the process
   binds Render's `PORT` and that the health check passes.
8. Verify `GET /api/v1/health` returns 200, `GET /api/v1/ready` returns 200,
   and `/docs`, `/redoc` and `/openapi.json` return 404 in production. To
   confirm live Supabase Storage access, upload, download and delete one small
   public attachment on a disposable test ticket; remember that `/ready` does
   not test Supabase Storage.
9. Set up external PostgreSQL dumps and Supabase object backups. Free Render
   Postgres and Supabase Free projects have no managed backups, and Supabase
   objects are not backed up automatically on the Free plan.
10. Monitor the free instance hours, Render bandwidth, database expiration
    date, Supabase Storage/egress usage, active-project count and project
    inactivity. Do not assume the free tiers are permanent or unlimited.

### Render rollback

Render's dashboard rollback reuses the target deploy's build artifact, Docker
command, health check path and environment values for that rollback, and
disables autodeploys so a later push does not redeploy the bad revision. It
does not roll back PostgreSQL or Supabase Storage, and the free plan can roll
back only to the two most recent previous deploys. Before rolling back:

1. Stop writes and take a fresh PostgreSQL dump and Supabase object backup.
2. Roll back the Render deploy only if the previous image is compatible with
   the current schema.
3. If a migration is not backward-compatible, restore the matching database
   and object backup instead of relying on the code rollback.
4. If the free Postgres database has expired, a code rollback cannot recover
   it; restore the external dump into a new database and update
   `DATABASE_URL`.

Do not mix a new schema with an old attachment layout, or an old database with
objects written by a newer version. See the rollback limitations above.

## Reverse proxy and request sizes

Terminate TLS at a reverse proxy and forward traffic to the container on the
port the process binds. Uvicorn is started with `--proxy-headers`; set
`FORWARDED_ALLOW_IPS` to the proxy address or network only. Do not use `*` on
an internet-facing service that is directly reachable, except for the Render
case described above. The rewritten client address is used by the
authentication rate limiter, so an incorrect trust setting either breaks
per-client limiting or lets clients spoof addresses.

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

Render terminates TLS and enforces its own request-size and timeout behavior;
keep the application limits at or below what Render allows. The Supabase
Storage upload path adds one outbound request per attachment, so account for
Supabase Storage latency in upload timeouts.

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
is a trade-off between login hashing CPU, memory and the database budget. Start
with two workers on a normal host and increase only after measuring load and
connection usage. On Render Free, use **one** worker for the 512 MB instance
unless you have measured memory and verified that more workers fit.

## Health and readiness

Both endpoints are public and require no authentication.

- `GET /api/v1/health` is the lightweight liveness endpoint. It returns 200
  whenever the process can serve HTTP and does not touch PostgreSQL, Redis or
  Supabase Storage. The Docker health check uses this endpoint.
- `GET /api/v1/ready` is the readiness endpoint. It runs a `SELECT 1` against
  the database and pings the active Redis rate-limit backend. It returns 200
  when both checks pass and 503 otherwise. The response contains only fixed
  status values such as `ok` or `unavailable`; exception details, connection
  strings and credentials are never returned. It does **not** test Supabase
  Storage.

Use liveness for container restarts and readiness for load-balancer or
orchestrator traffic admission. On Render, `/api/v1/health` is the recommended
health check path because it avoids restart loops during a Redis or PostgreSQL
outage. Use `/api/v1/ready` for a manual post-deploy check and external
monitoring. Do not use readiness as a liveness probe: a temporary Redis outage
should remove an instance from traffic, not restart it.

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
state. On Render Free, run the same commands from an external workstation
against the Postgres external URL; see the Render section above.

## Account provisioning

`python -m app.provision_accounts` provisions one fixed-role Admin and one
fixed-role Agent in a single database transaction. Run migrations first; the
script never creates schema and does not use `Base.metadata.create_all()`.
There is no API for creating or changing staff roles, so this CLI is the staff
provisioning path alongside `python -m app.create_admin`.

The script reads the normal application settings and prompts interactively for
the Admin full name, email, password and password confirmation, then the Agent
details. Password input uses `getpass`; passwords are hashed with the existing
`hash_password` function and are never echoed. Inputs use the existing
`UserCreate` validation conventions, emails are normalized to lowercase, and
the Admin and Agent emails must be different.

Provisioning behavior:

- Both accounts are added in one transaction with one commit. Passwords are
  stored only as Argon2 hashes.
- Roles are fixed to `admin` and `agent`; there is no role option or arbitrary
  role argument.
- Re-running with the exact existing Admin and Agent email/role pair is an
  idempotent no-op: both existing rows and their names, hashes and active state
  are left unchanged.
- If only one target email exists, either target email has the wrong role, or
  the two roles are swapped, the command aborts without creating or modifying
  any account.
- Unrelated existing accounts are never modified.
- Any failure triggers an explicit rollback; a failed run does not leave a
  partially provisioned Admin or Agent.
- The command never prints passwords, password hashes, database credentials,
  raw SQL errors or tracebacks.

Before opening a database session, the script prints a sanitized target
summary: backend, local/non-local classification, host, port and database name
for network databases, or only the database basename for SQLite. Usernames,
passwords, query strings and fragments are never displayed.

Production, staging and non-local database targets are guarded. On those
targets the script requires an interactive TTY (`sys.stdin.isatty()`) and asks
the operator to type `PROVISION` exactly. A missing TTY, wrong case or any other
confirmation aborts before a database connection is made. Only development or
test with a local database target skips this extra target confirmation; the
password confirmation prompts still apply.

Run it from a trusted workstation or a one-off container using the same
strict environment settings as the API. With Docker, allocate a TTY (`-it`) for
guarded targets and pass secrets by environment variable name rather than on
the command line:

```sh
docker run --rm -it --network resolvex \
  -e ENVIRONMENT=production \
  -e DEBUG=False \
  -e SECRET_KEY \
  -e DATABASE_URL \
  -e REDIS_URL \
  resolvex:4.1 python -m app.provision_accounts
```

`--network resolvex` must be a network that can reach PostgreSQL. If
`ATTACHMENT_STORAGE_BACKEND=supabase` is set, the Supabase Storage settings must
also be present because application settings validation runs at import time;
the provisioning command itself does not use attachment storage. Keep the
provisioned passwords in the approved secret store; do not paste them into
tickets, shell history, logs or repository files.

## Backup and restore

Back up PostgreSQL and attachment storage together. Attachment metadata lives
in PostgreSQL while the bytes live in local storage or Supabase Storage;
restoring only one side leaves dangling rows or orphaned files.

### PostgreSQL

Set `PG_DATABASE_URL` to the libpq form (`postgresql://...`) of the database URL,
not the SQLAlchemy `postgresql+psycopg://...` form, and use it for `pg_dump` and
`pg_restore`:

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

### Local attachment storage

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

### Supabase Storage attachment storage

Follow the Supabase Storage backup, restore and reconciliation procedure above.
In summary: quiesce writes, dump PostgreSQL, copy objects into a dated prefix
in a separate private backup bucket or provider, verify checksums, and restore
the database and object set from the same point in time. Free Render Postgres
and Supabase Free projects have no managed backups; the external dump is the
only database recovery mechanism on the free plan, and Supabase Free storage
limits apply to all copies.

### Restore order

1. Stop application traffic.
2. Restore PostgreSQL into a fresh database.
3. Restore the attachment tree or Supabase Storage objects with matching keys.
   For local storage, use ownership `10001:10001` for the container user.
4. Start the application with the matching image version and storage backend.
5. Check `/api/v1/ready`, logs and a sample public and internal attachment.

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

For Supabase Storage, a backend switch is only a complete rollback before new
Supabase writes. After new writes, reverse-sync the referenced objects to local
storage or restore a matched database and object backup. See the Supabase
Storage rollback limitations above. Render's deploy rollback does not revert
PostgreSQL or Supabase object data.

## Common operational failures

| Symptom | Likely cause and action |
| --- | --- |
| Startup fails with `Rate limiter backend is unavailable` | Redis is unreachable, credentials are wrong, or `REDIS_URL` is missing in staging/production. Check network and secret configuration. |
| Startup fails with `SUPABASE_STORAGE_..., ... must be configured` | `ATTACHMENT_STORAGE_BACKEND=supabase` is set but one or more required Supabase settings are missing. Add all five values and restart. |
| `/api/v1/ready` returns 503 with `database: unavailable` | PostgreSQL is down, the URL is wrong, the pool is exhausted, the free database expired, or the network is blocked. Check the database and connection budget. |
| `/api/v1/ready` returns 503 with `redis: unavailable` | Redis is down or unreachable. The API fails closed for rate-limited authentication. On Render Free, check whether Key Value is restarting or in maintenance. |
| `/api/v1/ready` returns 200 but attachment upload/download returns 500 `Attachment storage is unavailable` | Readiness does not test Supabase Storage. Check the bucket name, S3 key pair, endpoint, region, credential rotation, project pause state and network. Inspect logs for the safe operation/status warning. |
| Attachment upload returns 500 after a credential change | Workers cache the Supabase client. Restart or redeploy after changing the bucket, region, endpoint or S3 keys. |
| Attachment download returns 500 for some rows after a restore or migration | The database references keys that are missing from the bucket. Run the reconciliation procedure; do not delete metadata to hide the problem. |
| Supabase returns 403 or `AccessDenied` | The S3 access key pair is invalid, revoked or from another project, or the endpoint/region is wrong. Generate or copy the correct project S3 keys and restart. |
| Supabase Storage endpoint validation fails | `SUPABASE_STORAGE_ENDPOINT_URL` must be HTTPS, have a valid host, no credentials, no query/fragment and the exact `/storage/v1/s3` path. Use the direct storage hostname and remove the bucket name from the endpoint. |
| Attachment operations fail after normally working | The Supabase Free project may be paused after one week of inactivity, or its 1 GB storage/5 GB egress allowance may be exhausted. Check dashboard usage and project status; verify current Free terms. |
| Startup rejects `SECRET_KEY` | The key is shorter than 32 characters or contains a placeholder fragment. Generate a new secret. |
| Startup rejects `DATABASE_URL` | Staging/production require an explicit PostgreSQL URL; SQLite is not supported. |
| Startup rejects `REDIS_URL` | Staging/production require an explicit `redis://` or `rediss://` URL. |
| `/docs`, `/redoc` or `/openapi.json` return 404 | Expected in production; documentation is disabled there. |
| Uploads return 413 | The proxy limit is below the attachment allowance, or the file exceeds `ATTACHMENT_MAX_SIZE_BYTES`. Align the limits. |
| `Permission denied` under `/data/attachments` | The mounted directory is not writable by UID/GID `10001`. Fix ownership or use the image's named volume. With Supabase Storage, this path is not used for objects. |
| PostgreSQL reports too many connections | Worker count multiplied by 15 exceeds the server budget. Reduce `WEB_CONCURRENCY` or raise `max_connections`/use a pooler. |
| Alembic reports multiple heads | The migration chain is not linear. Resolve the branch and keep exactly one head before deploying. |
| Container health check fails | The process is not listening, startup configuration is invalid, or the port is blocked. Inspect logs and `/api/v1/health`. |
| Render deploy fails with no open port | The process did not bind Render's `PORT`. Check that the Docker command uses `$PORT` and not a hard-coded `8000`. |
| Render free service is slow on the first request | It spun down after idle. Retry after the cold start; this is expected on the free plan. |
| Render free Postgres is unavailable after about 30 days | The free database expired. Restore the external dump into a new database and update `DATABASE_URL`; verify the current grace period. |
| Render free services are suspended | Free instance hours or bandwidth were exhausted, or service-initiated traffic was too high. Wait for the next month or reduce usage; do not assume paid overages are acceptable. |
| Timestamps look shifted | PostgreSQL sessions are forced to UTC. Keep clients and reports in UTC and do not override the session timezone. |
| `provision_accounts` exits with a TTY or confirmation error | Production, staging and non-local database targets require an interactive terminal and the exact confirmation `PROVISION`. Run the command interactively from a trusted workstation or with `docker run -it`; no database connection was attempted. |
| `provision_accounts` reports existing accounts do not match the required pair | A target email is partially present, belongs to another role, or the Admin/Agent roles are swapped. The transaction rolled back without changes. Inspect the existing accounts before retrying; do not delete unrelated users blindly. |
| `provision_accounts` reports a database operation failure | No accounts were changed and the transaction was rolled back. Check `/api/v1/ready`, `DATABASE_URL`, network access and that migrations have run. The command intentionally hides raw SQL details; inspect database logs if needed. |

## Security notes

- The image runs as a non-root user and contains no `.env` or local database.
- `/docs`, `/redoc` and `/openapi.json` are disabled when
  `ENVIRONMENT=production`.
- Secrets are supplied at runtime. Do not bake them into images or build args.
  Render injects environment variables as Docker build arguments; the
  Dockerfile must never declare secret `ARG` or `ENV` values.
- The local attachment directory is private; do not mount it under a static web
  root.
- The Supabase Storage bucket is private. Do not enable public bucket access,
  public object URLs, signed/presigned URLs, browser access or public storage
  policies.
- Supabase S3 access keys grant full access to all S3 operations across all
  buckets in the project and bypass RLS policies, so treat them as
  server-side project-wide secrets. Store them only in the secret manager or
  protected deployment environment, rotate them through the dashboard and
  restart the deployment.
- Supabase credentials and SDK details are never returned in API responses.
  The application masks secret settings and maps storage failures to a generic
  error; do not weaken that behavior in operator tooling.
- Keep `DEBUG=False` in staging and production.
- Rotate `SECRET_KEY` and Redis credentials through your secret manager, then
  restart the deployment. Rotating `SECRET_KEY` signs out all users.
- Free tiers are not a security or durability guarantee. Render Free and
  Supabase Free plan terms, quotas, inactivity pauses, backup exclusions,
  expiration and payment requirements can change; verify them before handling
  real user data.
