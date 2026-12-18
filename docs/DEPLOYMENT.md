# ResolveX production deployment

This document covers the production image, Docker and Render deployment,
Cloudflare R2 attachment storage, runtime configuration, health checks,
migrations, backups, rollback and the operational limits of the application.
The API requires **Python 3.14**; the production image is based on
`python:3.14-slim` and installs only the hashed runtime lock in
`requirements.txt`.

Two attachment backends are supported:

- `local` (default): private files under `ATTACHMENT_STORAGE_DIR`, normally a
  Docker volume. Suitable for a single Docker host with a durable volume.
- `r2`: private Cloudflare R2 object storage. Required for Render because the
  Render filesystem is ephemeral.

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
| `ATTACHMENT_STORAGE_BACKEND` | `local` (default) or `r2` |
| `ATTACHMENT_STORAGE_DIR` | Private writable path for `local`; image default `/data/attachments` |
| `R2_ACCOUNT_ID` | Required when `ATTACHMENT_STORAGE_BACKEND=r2` |
| `R2_BUCKET_NAME` | Required when `ATTACHMENT_STORAGE_BACKEND=r2`; private bucket |
| `R2_ACCESS_KEY_ID` | Required when `ATTACHMENT_STORAGE_BACKEND=r2`; bucket-scoped |
| `R2_SECRET_ACCESS_KEY` | Required when `ATTACHMENT_STORAGE_BACKEND=r2`; keep secret |
| `R2_ENDPOINT_URL` | Optional; must be an HTTPS S3 endpoint |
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
`REDIS_URL`, `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` are treated as
secrets and are masked in settings output. `R2_ACCOUNT_ID` and
`R2_BUCKET_NAME` are identifiers, not secrets, but should still not be exposed
unnecessarily.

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

`ATTACHMENT_STORAGE_DIR`, `ATTACHMENT_STORAGE_BACKEND` and the R2 settings are
not used by migrations. Do not reuse a migration container's environment for
anything other than the migration command.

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
spin-down while database rows remain. Use `ATTACHMENT_STORAGE_BACKEND=r2` on
Render.

### R2 backend

The R2 backend stores the same key layout in a private bucket. Uploads are
validated into a short-lived file in the container's temporary directory, then
sent with `PutObject`; downloads are streamed through the authenticated API.
The bucket is never used as a public file host, and the application does not
generate public or presigned URLs.

When `ATTACHMENT_STORAGE_BACKEND=r2`, the application validates the four
required R2 settings at startup but does **not** contact R2 until the first
attachment operation. A wrong bucket, revoked token or network failure is
therefore not detected by `/api/v1/ready`; use the staging smoke test in this
guide before trusting a deployment.

## Cloudflare R2 deployment

### Cost and account prerequisites

As of December 2026, Cloudflare documents an R2 free tier for **Standard**
storage of 10 GB-month, 1 million Class A operations and 10 million Class B
operations per month, with no egress charge. Verify the current R2 pricing page
before deployment; quotas and rates can change.

R2 is not enabled by simply creating a bucket. Cloudflare requires completing
an R2 subscription/checkout flow before API tokens can be created, and a
payment method may be required even when usage remains inside the free tier.
Do not assume that a $0 usage bill means no billing relationship exists.
Storage or operation overages can create charges if a payment method is
attached, and the Infrequent Access storage class is **not** covered by the free
tier. Do not enable paid storage classes or paid resources as part of this
guide.

The 10 GB free allowance is shared by all objects in the account, including
backup copies. A second copy of every attachment doubles storage usage. Plan
backups within the allowance, or store them outside R2 under a separate
provider's terms.

### Create a private bucket

1. In the Cloudflare dashboard, open **R2 object storage** and complete the
   R2 subscription/checkout flow if prompted.
2. Create a bucket, for example `resolvex-attachments-prod`.
   Bucket names may contain only lowercase letters, numbers and hyphens, must
   be 3-63 characters long, and must not begin or end with a hyphen.
3. Use **Standard** storage. Do not select Infrequent Access for this
   workload.
4. Leave public access disabled. R2 buckets are private by default.
5. If you require a specific data jurisdiction, create the bucket in that
   jurisdiction and record the jurisdiction-specific endpoint described below.
6. In the bucket's settings, confirm that there is no Public Development URL
   (`r2.dev`) and no connected custom domain. The bucket's public access status
   should show that public access is not allowed.

Do not enable the `r2.dev` development URL, do not connect a custom domain and
do not create a public bucket policy. R2's S3 API does not implement object
ACLs, and the application never sets an ACL; do not attempt to add one.

### Create bucket-scoped Object Read & Write credentials

1. In **R2 > Account Details**, select **Manage** next to **API Tokens**.
2. Create an **Account API token** where possible. An account-owned token is
   tied to the Cloudflare account rather than to an individual person; a user
   token becomes inactive if that user is removed. Use the least-privilege
   choice available to your account.
3. Set the permission to **Object Read & Write**.
4. Scope the token to the single ResolveX bucket. Do not use an account-wide
   **Admin Read & Write** token.
5. Create the token and copy the **Access Key ID** and **Secret Access Key**
   immediately. Cloudflare shows the secret only once.
6. Store both values in a secret manager. Never commit them, paste them into a
   ticket, or include them in build arguments, logs or screenshots.
7. Record the Cloudflare **Account ID** from the dashboard. This is
   `R2_ACCOUNT_ID`; it is not the same as the Access Key ID.

The application uses `PutObject`, `GetObject`, `DeleteObject` and
`HeadObject`. Migration and backup procedures also list objects, so the
bucket-scoped **Object Read & Write** permission is the intended scope.

Use a separate bucket and a separate token for staging. Never point a staging
deployment at the production bucket or reuse production credentials.

### Configure the application

Set the following variables in the deployment environment:

```dotenv
ATTACHMENT_STORAGE_BACKEND=r2
R2_ACCOUNT_ID=<cloudflare-account-id>
R2_BUCKET_NAME=resolvex-attachments-prod
R2_ACCESS_KEY_ID=<access-key-id>
R2_SECRET_ACCESS_KEY=<secret-access-key>
# Optional. Leave unset to derive the endpoint from R2_ACCOUNT_ID.
# R2_ENDPOINT_URL=https://<cloudflare-account-id>.r2.cloudflarestorage.com
```

The default endpoint is:

```text
https://<R2_ACCOUNT_ID>.r2.cloudflarestorage.com
```

Jurisdiction-specific buckets must use their matching endpoint:

| Jurisdiction | Endpoint |
| --- | --- |
| Default | `https://<ACCOUNT_ID>.r2.cloudflarestorage.com` |
| European Union | `https://<ACCOUNT_ID>.eu.r2.cloudflarestorage.com` |
| FedRAMP | `https://<ACCOUNT_ID>.fedramp.r2.cloudflarestorage.com` |
| United States | `https://<ACCOUNT_ID>.us.r2.cloudflarestorage.com` |

`R2_ACCOUNT_ID` remains required by settings validation even when
`R2_ENDPOINT_URL` is set. `R2_ENDPOINT_URL` must:

- use `https://` (plain HTTP is rejected);
- include a valid hostname;
- not include a username, password, query string or fragment;
- have no path other than `/` (do not append the bucket name);
- point at the R2 S3 endpoint, not the Cloudflare REST API or a public bucket
  URL.

The application uses the S3 region `auto` and signature version `v4`; no region
setting is required. `ATTACHMENT_STORAGE_DIR` is ignored when the backend is
`r2`, so the image's `/data/attachments` path is not used for R2 objects and
does not need a persistent disk.

The R2 client is created lazily on the first attachment request and cached for
the process lifetime. Changing credentials, bucket name or endpoint therefore
requires a process restart or redeploy; editing the environment of an
already-running process has no effect. Missing required settings fail startup,
but invalid credentials or a missing bucket fail at the first upload or
download with a generic HTTP 500 response.

### HTTPS and credential handling

- All R2 API calls use HTTPS. The application rejects an `R2_ENDPOINT_URL` that
  is not HTTPS and uses the normal system certificate trust store. Do not
  disable TLS verification or route R2 traffic through a TLS-terminating proxy
  that re-encrypts with an untrusted certificate.
- Keep `R2_SECRET_ACCESS_KEY` and `R2_ACCESS_KEY_ID` in a secret manager or a
  deployment platform's protected environment settings. Restrict who can view
  or edit the deployment environment.
- On Render, environment variables are also injected as Docker build arguments.
  The supplied Dockerfile has no `ARG` or secret `ENV` instructions, so these
  values are not copied into the image. Never add `ARG R2_SECRET_ACCESS_KEY` or
  similar instructions to the Dockerfile.
- Do not log request headers, environment dumps or SDK exception messages. The
  application masks `SecretStr` settings and maps R2 failures to generic
  responses, but operator tooling must not defeat that.
- Do not put R2 credentials in a URL, a query string, a Docker `--build-arg`,
  a CI log or a repository secret that is exposed to pull requests.

### Private bucket expectations

The bucket must remain private. Specifically:

- Do not enable the public `r2.dev` development URL.
- Do not connect a custom domain to the bucket.
- Do not create or enable any public bucket policy.
- Do not use object ACLs or `x-amz-acl`; R2's S3 API does not implement them,
  and the application never sends them.
- Do not generate or distribute presigned URLs. Downloads must go through the
  authenticated ResolveX API, which enforces ticket visibility and returns
  `Cache-Control: private, no-store`.
- Do not expose bucket names, object keys or endpoint URLs in client
  applications, logs, analytics or error messages.
- Do not configure a public CORS policy for browser uploads. All R2 access is
  server-side.

To verify privacy, use the Cloudflare dashboard: the bucket's Public
Development URL must be disabled, no custom domain must be connected, and
public access must be reported as not allowed. A request to the S3 endpoint
without valid credentials should be rejected. Do not enable public access just
to test it.

### Credential rotation

Rotate R2 credentials without changing object keys or database rows:

1. Create a new bucket-scoped **Object Read & Write** token for the same
   bucket. Keep the old token valid during the overlap.
2. Update `R2_ACCESS_KEY_ID` and `R2_SECRET_ACCESS_KEY` in the deployment
   environment and trigger a redeploy or restart. A running worker will not
   pick up the new values without a restart.
3. Verify an upload, a download and a delete through the API, and confirm the
   object appears and disappears in the bucket.
4. Revoke the old token in Cloudflare.
5. If a credential is exposed, revoke it immediately instead of waiting for
   the overlap; expect brief attachment failures while instances restart.

Do not rotate by deleting the old token first. Do not treat a bucket-name or
account change as a credential rotation; moving to a different bucket requires
copying objects and is a data migration.

### Backup, consistency and recovery

Attachment metadata lives in PostgreSQL while bytes live in R2. A backup is
only useful if the database and objects come from the same point in time.
Restoring only one side leaves dangling rows or orphaned objects.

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
   regularly. Free Render Postgres does not provide managed backups, so this
   external dump is mandatory on the free plan.

For example, dump the database with:

```sh
pg_dump --format=custom --no-owner \
  --file=/backups/resolvex-$(date +%Y%m%dT%H%M%S).dump \
  "$PG_DATABASE_URL"
```

Configure a separate rclone remote and a separate bucket-scoped token for the
backup bucket. Do not reuse the production token. For a bucket-scoped token,
set `no_check_bucket = true` in the rclone remote configuration, because the
token may not have `HeadBucket` permission:

```toml
[r2prod]
type = s3
provider = Cloudflare
access_key_id = <production-access-key-id>
secret_access_key = <production-secret-access-key>
endpoint = https://<ACCOUNT_ID>.r2.cloudflarestorage.com
acl = private
no_check_bucket = true

[r2backup]
type = s3
provider = Cloudflare
access_key_id = <backup-access-key-id>
secret_access_key = <backup-secret-access-key>
endpoint = https://<ACCOUNT_ID>.r2.cloudflarestorage.com
acl = private
no_check_bucket = true
```

```sh
rclone copy "r2prod:resolvex-attachments-prod" \
  "r2backup:resolvex-attachments-backup/$(date -u +%Y%m%dT%H%M%SZ)" \
  --checksum --immutable
rclone check "r2prod:resolvex-attachments-prod" \
  "r2backup:resolvex-attachments-backup/<timestamp>" \
  --checksum
```

Cloudflare's rclone example includes `acl = private`. R2's S3 API does not
implement ACL headers, so bucket privacy still depends on keeping the bucket
private and restricting API tokens.

If the backup bucket is in a different Cloudflare account or a different
provider, use that provider's endpoint and credentials. Storage for the backup
copy counts against that account's quota; verify the terms.

#### Restore order

1. Stop application traffic.
2. Restore PostgreSQL into a fresh database from the chosen dump.
3. Restore the matching object set into the target bucket. If the backup uses
   a dated prefix, copy the **contents** of that prefix to the bucket root so
   the original keys are restored exactly.
4. Verify object counts and checksums against the restored database.
5. Start the application with the matching image version and R2 settings.
6. Check `/api/v1/ready`, inspect logs and download a sample public and
   internal attachment.

For example, restore the object set with:

```sh
rclone copy "r2backup:resolvex-attachments-backup/<timestamp>" \
  "r2prod:resolvex-attachments-prod" --checksum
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
rclone lsf -R --files-only r2prod:resolvex-attachments-prod \
  | sort > /tmp/resolvex-bucket-keys.txt
cut -f1 /tmp/resolvex-attachment-checksums.tsv \
  | sort > /tmp/resolvex-db-keys.txt
comm -23 /tmp/resolvex-db-keys.txt /tmp/resolvex-bucket-keys.txt  # missing objects
comm -13 /tmp/resolvex-db-keys.txt /tmp/resolvex-bucket-keys.txt  # orphan objects
```

A full checksum check downloads each object and compares its SHA-256 digest
with the database. R2's ETag is not the application's SHA-256 checksum, so do
not compare the ETag to `checksum_sha256`:

```sh
while IFS=$'\t' read -r key expected; do
  actual="$(rclone cat "r2prod:resolvex-attachments-prod/$key" | sha256sum | cut -d' ' -f1)"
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

Do not enable R2 lifecycle rules that expire or transition the ResolveX prefix.
The application does not create temporary objects in the bucket, and an
unexpected lifecycle rule can delete live attachments. R2's S3 API does not
provide bucket versioning or object lock, so external backups are the
recovery mechanism.

### Migrating local attachments to R2

The local and R2 backends use identical object keys
(`public/xx/yy/<uuid>` and `internal/xx/yy/<uuid>`). Migration therefore copies
bytes without renaming keys and without changing database rows. The database's
SHA-256 checksums remain valid because the bytes are not modified.

Before the maintenance window:

- Inventory the attachment count and total size. Confirm the R2 free allowance
  can hold the objects plus any backup copy.
- Back up PostgreSQL and the local attachment tree.
- Rehearse the procedure against a private staging bucket.
- Confirm the R2 token is bucket-scoped and that the bucket is private.
- Confirm the local tree contains only `public/` and `internal/` plus the
  private `.tmp/` staging directory. Never copy `.tmp/`.

During the maintenance window:

1. Stop writes. Stop the application or block upload and delete requests, and
   wait for in-flight requests to complete.
2. Take a fresh PostgreSQL dump and a fresh local storage backup.
3. Export the referenced keys from the database.
4. Copy only those keys to R2. `rclone copy` preserves relative paths, so the
   keys remain unchanged. `--checksum` verifies content during transfer.
5. Verify before switching traffic:
   - every database key exists in the local tree and in R2;
   - R2 has no unexpected objects under the ResolveX prefixes (record and
     review any extras before deleting anything);
   - SHA-256 matches the database for every copied object.
6. Set `ATTACHMENT_STORAGE_BACKEND=r2` and the R2 settings, then restart or
   redeploy. Keep the local storage tree read-only and intact.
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

rclone copy /data/attachments r2prod:resolvex-attachments-prod \
  --files-from /tmp/resolvex-attachment-keys.txt \
  --checksum --transfers 4 --checkers 8
```

If the local storage is a Docker named volume, mount it read-only into a
temporary rclone container rather than copying it onto the host:

```sh
docker run --rm -it \
  --volume resolvex-attachments:/data/attachments:ro \
  --volume "$HOME/.config/rclone:/root/.config/rclone:ro" \
  --volume /tmp/resolvex-attachment-keys.txt:/tmp/resolvex-attachment-keys.txt:ro \
  rclone/rclone copy /data/attachments r2prod:resolvex-attachments-prod \
  --files-from /tmp/resolvex-attachment-keys.txt --checksum
```

The `--files-from` path must be readable inside the container, as shown by the
last volume mount.

After cutover, new uploads go only to R2. The local copy becomes a historical
snapshot. Do not delete it until the R2 backup has been verified and retained
for the required period.

### Rollback limitations after new R2 writes

Before any new R2 write, rollback is simple: set
`ATTACHMENT_STORAGE_BACKEND=local`, keep the local tree in place, and restart.
The local copy is unchanged, and no database rows were added or removed.

After new R2 writes, a backend switch is **not** a complete rollback:

- New uploads exist only in R2. Database rows point at keys that are absent
  from the local tree, so downloads fail if the application is switched back
  to `local` without a reverse copy.
- Deletes performed in R2 do not remove the old local files. Switching back to
  `local` leaves unreferenced files, which are orphans but not data loss.
- Restoring a pre-cutover database while keeping the R2 bucket removes the
  metadata for new uploads and turns those objects into orphans. Restoring an
  old object set while keeping a newer database creates missing objects.
- Render's dashboard rollback reuses the target deploy's build artifact,
  Docker command and environment values for that rollback only, and disables
  autodeploys; it does not roll back PostgreSQL or R2. Render's free plan can
  roll back only to the two most recent previous deploys.

To roll back after new writes, choose one of these two procedures:

1. **Reverse sync then switch back:** stop writes, copy every key referenced by
   the current database from R2 to the local tree, verify checksums, then
   switch to `local` and restart. Keep R2 read-only until the rollback is
   confirmed.
2. **Restore a matched backup:** stop writes, restore PostgreSQL and the
   object set from the same pre-cutover backup, then start the previous image.
   This discards all post-cutover writes; record and communicate that loss.

Never mix a database from one point in time with an object set from another
without running the reconciliation procedure. Rotating `SECRET_KEY` is not a
rollback mechanism; it invalidates all existing access tokens.

### Safe staging smoke test

Use a dedicated private staging bucket, a dedicated bucket-scoped token and a
staging database/Redis. Do not use production data or production credentials.
Render Free allows only one free Postgres and one free Key Value instance per
workspace, so a Render-hosted staging service cannot have separate free data
stores from a Render-hosted production service in the same workspace. Run this
smoke test on a local Docker host, in a second Render workspace (also subject to
the Free limits), or while the single free database is still disposable; never
point staging at the production bucket or reuse production credentials.

1. Create a private bucket such as `resolvex-attachments-staging` and a
   bucket-scoped **Object Read & Write** token for it. Leave all public access
   disabled. Configure a local rclone remote named `r2staging` for the staging
   bucket's endpoint with the staging token, `acl = private` and
   `no_check_bucket = true`, following the production remote pattern above.
2. Configure a staging deployment with `ENVIRONMENT=staging`, `DEBUG=False`,
   staging `DATABASE_URL` and `REDIS_URL`, `ATTACHMENT_STORAGE_BACKEND=r2`,
   the staging R2 settings, `WEB_CONCURRENCY=1` and
   `FORWARDED_ALLOW_IPS=*` on Render.
3. Deploy or restart. Confirm `GET /api/v1/health` returns 200 and
   `GET /api/v1/ready` returns 200. Remember that readiness does not test R2.
4. Create a test ticket and upload a small allowed file (for example a PDF or
   PNG) through the public attachment endpoint. Confirm:
   - the upload returns 201;
   - the response contains no bucket name, object key, endpoint or credential;
   - `rclone lsf -R r2staging:resolvex-attachments-staging` shows a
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
   new instance can read them from R2.
7. Delete both attachments through the API. Confirm the database rows are gone
   and the corresponding objects are gone from the bucket.
8. Inspect logs for credentials, bucket names, object keys and SDK exception
   details. The application logs only the operation name, exception type name
   and, when available, the HTTP status code for R2 failures.
9. If this is a disposable staging database, remove or reset the test ticket,
   note and related rows with your normal staging cleanup procedure. Keep the
   staging bucket private even after the test.

This procedure uses a few Class A/B operations and a small amount of storage,
but verify the current free-tier quotas and any payment-method requirement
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
9. Do not attach a persistent disk. Free services cannot use one, and the R2
   backend does not need it.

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
| `ATTACHMENT_STORAGE_BACKEND` | `r2` |
| `R2_ACCOUNT_ID` | Cloudflare account ID |
| `R2_BUCKET_NAME` | Private R2 bucket name |
| `R2_ACCESS_KEY_ID` | Bucket-scoped token access key ID |
| `R2_SECRET_ACCESS_KEY` | Bucket-scoped token secret access key |
| `R2_ENDPOINT_URL` | Optional; set for a jurisdiction-specific bucket |
| `ATTACHMENT_MAX_SIZE_BYTES` | `10485760` (default maximum) |
| `MAX_REQUEST_BODY_SIZE_BYTES` | `1048576` (default) |
| `WEB_CONCURRENCY` | `1` for the free 512 MB instance unless you have verified more |
| `FORWARDED_ALLOW_IPS` | `*` on Render; see the warning below |
| `HSTS_MAX_AGE_SECONDS` | Optional; only when the public endpoint is HTTPS-only |

Render sets `PORT` itself; do not add it unless you have a specific reason.
`ATTACHMENT_STORAGE_DIR` is not needed with R2; the image's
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
  files. Use R2 for attachments. A local backend would leave database rows
  pointing at missing files.
- **Resources:** 0.1 CPU and 512 MB RAM. One Uvicorn worker is the safe
  starting point. Argon2 login hashing is CPU-intensive and may be slow on this
  plan. Monitor memory and do not run load tests against the free instance.
- **Instance hours:** Render grants 750 free instance hours per workspace per
  month. A single always-running service uses most of that. When the hours are
  exhausted, all free web services in the workspace are suspended until the
  next month; unused hours do not roll over.
- **Bandwidth:** the Hobby workspace includes 5 GB of outbound bandwidth per
  month at the time of writing. Attachment uploads to R2 and API responses
  (including downloads) count as outbound traffic. Overages are billed if a
  payment method is attached; otherwise Render suspends free services for the
  remainder of the month. Verify the current included amount and rates.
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

1. Complete the R2 staging smoke test with a staging bucket, staging token and
   staging database/Redis as described above. Never use the production bucket
   or production credentials for the test.
2. Create a separate private production R2 bucket and bucket-scoped token.
   Keep the staging and production R2 settings distinct.
3. Create the Render Postgres database and Key Value instance in the same
   region. Record their internal URLs. Remember that the free Postgres 30-day
   lifetime starts when the database is created.
4. Create the Docker web service on the Free plan with the health check path
   `/api/v1/health` and no persistent disk.
5. Add the production environment variables from the table above. Use
   `ENVIRONMENT=production`, `WEB_CONCURRENCY=1` and `FORWARDED_ALLOW_IPS=*`.
   Keep secrets out of the repository.
6. Run migrations from a trusted workstation against the Postgres external URL
   before sending production traffic.
7. Deploy the service. Watch the build and runtime logs. Confirm the process
   binds Render's `PORT` and that the health check passes.
8. Verify `GET /api/v1/health` returns 200, `GET /api/v1/ready` returns 200,
   and `/docs`, `/redoc` and `/openapi.json` return 404 in production. To
   confirm live R2 access, upload, download and delete one small public
   attachment on a disposable test ticket; remember that `/ready` does not test
   R2.
9. Set up external PostgreSQL dumps and R2 object backups. Free Render
   Postgres has no managed backups, and R2 objects are not backed up
   automatically.
10. Monitor the free instance hours, bandwidth, database expiration date and
    R2 usage. Do not assume the free tiers are permanent or unlimited.

### Render rollback

Render's dashboard rollback reuses the target deploy's build artifact, Docker
command, health check path and environment values for that rollback, and
disables autodeploys so a later push does not redeploy the bad revision. It
does not roll back PostgreSQL or R2, and the free plan can roll back only to
the two most recent previous deploys. Before rolling back:

1. Stop writes and take a fresh PostgreSQL dump and R2 object backup.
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
keep the application limits at or below what Render allows. The R2 upload path
adds one outbound request per attachment, so account for R2 latency in upload
timeouts.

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
  R2. The Docker health check uses this endpoint.
- `GET /api/v1/ready` is the readiness endpoint. It runs a `SELECT 1` against
  the database and pings the active Redis rate-limit backend. It returns 200
  when both checks pass and 503 otherwise. The response contains only fixed
  status values such as `ok` or `unavailable`; exception details, connection
  strings and credentials are never returned. It does **not** test R2.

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

## Backup and restore

Back up PostgreSQL and attachment storage together. Attachment metadata lives
in PostgreSQL while the bytes live in local storage or R2; restoring only one
side leaves dangling rows or orphaned files.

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

### R2 attachment storage

Follow the R2 backup, restore and reconciliation procedure above. In summary:
quiesce writes, dump PostgreSQL, copy objects into a dated prefix in a separate
private backup bucket, verify checksums, and restore the database and object
set from the same point in time. Free Render Postgres has no managed backups;
the external dump is the only database recovery mechanism on the free plan.

### Restore order

1. Stop application traffic.
2. Restore PostgreSQL into a fresh database.
3. Restore the attachment tree or R2 objects with matching keys. For local
   storage, use ownership `10001:10001` for the container user.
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

For R2, a backend switch is only a complete rollback before new R2 writes. After
new writes, reverse-sync the referenced objects to local storage or restore a
matched database and object backup. See the R2 rollback limitations above.
Render's deploy rollback does not revert PostgreSQL or R2 data.

## Common operational failures

| Symptom | Likely cause and action |
| --- | --- |
| Startup fails with `Rate limiter backend is unavailable` | Redis is unreachable, credentials are wrong, or `REDIS_URL` is missing in staging/production. Check network and secret configuration. |
| Startup fails with `R2_ACCOUNT_ID, ... must be configured` | `ATTACHMENT_STORAGE_BACKEND=r2` is set but one or more R2 settings are missing. Add all required values and restart. |
| `/api/v1/ready` returns 503 with `database: unavailable` | PostgreSQL is down, the URL is wrong, the pool is exhausted, the free database expired, or the network is blocked. Check the database and connection budget. |
| `/api/v1/ready` returns 503 with `redis: unavailable` | Redis is down or unreachable. The API fails closed for rate-limited authentication. On Render Free, check whether Key Value is restarting or in maintenance. |
| `/api/v1/ready` returns 200 but attachment upload/download returns 500 `Attachment storage is unavailable` | Readiness does not test R2. Check the bucket name, token scope, endpoint, credential rotation and R2 status. Inspect logs for the safe operation/status warning. |
| Attachment upload returns 500 after a credential change | Workers cache the R2 client. Restart or redeploy after changing R2 settings. |
| Attachment download returns 500 for some rows after a restore or migration | The database references keys that are missing from the bucket. Run the reconciliation procedure; do not delete metadata to hide the problem. |
| R2 returns 403 or `AccessDenied` | The token is not scoped to the bucket, lacks Object Read & Write, is expired or revoked, or the endpoint is wrong. Create a correctly scoped token and restart. |
| R2 endpoint validation fails | `R2_ENDPOINT_URL` must be HTTPS, have a valid host, no credentials, no query/fragment and no non-root path. Remove the bucket name from the endpoint. |
| Startup rejects `SECRET_KEY` | The key is shorter than 32 characters or contains a placeholder fragment. Generate a new secret. |
| Startup rejects `DATABASE_URL` | Staging/production require an explicit PostgreSQL URL; SQLite is not supported. |
| Startup rejects `REDIS_URL` | Staging/production require an explicit `redis://` or `rediss://` URL. |
| `/docs`, `/redoc` or `/openapi.json` return 404 | Expected in production; documentation is disabled there. |
| Uploads return 413 | The proxy limit is below the attachment allowance, or the file exceeds `ATTACHMENT_MAX_SIZE_BYTES`. Align the limits. |
| `Permission denied` under `/data/attachments` | The mounted directory is not writable by UID/GID `10001`. Fix ownership or use the image's named volume. With R2, this path is not used for objects. |
| PostgreSQL reports too many connections | Worker count multiplied by 15 exceeds the server budget. Reduce `WEB_CONCURRENCY` or raise `max_connections`/use a pooler. |
| Alembic reports multiple heads | The migration chain is not linear. Resolve the branch and keep exactly one head before deploying. |
| Container health check fails | The process is not listening, startup configuration is invalid, or the port is blocked. Inspect logs and `/api/v1/health`. |
| Render deploy fails with no open port | The process did not bind Render's `PORT`. Check that the Docker command uses `$PORT` and not a hard-coded `8000`. |
| Render free service is slow on the first request | It spun down after idle. Retry after the cold start; this is expected on the free plan. |
| Render free Postgres is unavailable after about 30 days | The free database expired. Restore the external dump into a new database and update `DATABASE_URL`; verify the current grace period. |
| Render free services are suspended | Free instance hours or bandwidth were exhausted, or service-initiated traffic was too high. Wait for the next month or reduce usage; do not assume paid overages are acceptable. |
| Timestamps look shifted | PostgreSQL sessions are forced to UTC. Keep clients and reports in UTC and do not override the session timezone. |

## Security notes

- The image runs as a non-root user and contains no `.env` or local database.
- `/docs`, `/redoc` and `/openapi.json` are disabled when
  `ENVIRONMENT=production`.
- Secrets are supplied at runtime. Do not bake them into images or build args.
  Render injects environment variables as Docker build arguments; the
  Dockerfile must never declare secret `ARG` or `ENV` values.
- The local attachment directory is private; do not mount it under a static web
  root.
- The R2 bucket is private. Do not enable public access, public development
  URLs, custom domains, public bucket policies, ACLs or presigned URLs.
- Use bucket-scoped Object Read & Write tokens, not account-wide admin tokens.
  Rotate them through the secret manager and restart the deployment.
- R2 credentials and SDK details are never returned in API responses. The
  application masks secret settings and maps storage failures to a generic
  error; do not weaken that behavior in operator tooling.
- Keep `DEBUG=False` in staging and production.
- Rotate `SECRET_KEY` and Redis credentials through your secret manager, then
  restart the deployment. Rotating `SECRET_KEY` signs out all users.
- Free tiers are not a security or durability guarantee. Render Free and R2
  free-tier terms, quotas, expiration and payment requirements can change;
  verify them before handling real user data.
