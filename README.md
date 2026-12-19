# ResolveX API

Helpdesk & Customer Support Management API built with FastAPI, SQLAlchemy 2.0,
SQLite (default) or PostgreSQL 17, Alembic, JWT authentication and Argon2
password hashing.

**Runtime requirement:** Python 3.14. The production image is built on
`python:3.14-slim`; see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for the
production deployment guide.

## Phase 1
- FastAPI application foundation
- SQLite + SQLAlchemy 2.0
- Alembic migrations
- JWT authentication
- Argon2 password hashing
- Admin, Agent, Customer roles
- User registration, login, profile and admin user listing
- Pytest coverage for authentication

## Phase 2
- Ticket categories and tickets data model
- Ticket creation, role-scoped listing and detail retrieval
- Ticket content editing for customers (own open tickets) and admins
- Admin-only ticket assignment, reassignment and unassignment
- Agent-specific listing of assigned tickets
- Ticket lifecycle status transitions for admins and assigned agents
- Ticket priority management for admins and assigned agents
- Role-scoped ticket search, filtering, sorting and pagination
- Comprehensive lifecycle, authorization, validation and regression tests

## Phase 3
- Ticket conversations with chronological, paginated messages
- Role-scoped message access for customers, assigned agents and admins
- Closed tickets remain readable but reject new messages
- Minimal author information in message responses
- Staff-only internal notes with a dedicated model and table
- Internal notes are isolated from customer-facing message and ticket responses
- Public ticket attachments and staff-only internal-note attachments
- Private attachment storage (local filesystem or Supabase Storage) with separate
  `public/` and `internal/` prefixes, server-generated UUID keys and SHA-256
  checksums
- Signature-based content validation, filename sanitization and a 10 MiB limit
- Attachment downloads are served as private, non-cacheable attachments with
  `X-Content-Type-Options: nosniff`
- Append-only ticket activity timeline with public/internal event visibility,
  minimal ID-only metadata and staff actor masking for customers
- In-app ticket notifications for customers, agents and admins, created in the
  same transaction as ticket events and scoped to current ticket visibility

## Phase 4
- Five read-only dashboard endpoints for overview, trends, distribution, agent
  performance and customer insights
- Role-scoped aggregate SQL that reuses ticket visibility before grouping
- Inclusive UTC date filters, zero-filled daily/ISO-week trend buckets and a
  366-day trend limit
- Aggregate-only customer insights with no customer identities
- Public-message activity counts that exclude internal notes
- No new database migration, cache, worker, export or frontend

## Roles and permissions

| Capability | Customer | Agent | Admin |
| --- | --- | --- | --- |
| Create tickets | Yes, for self | No | No |
| List/read tickets | Own tickets | Assigned tickets | All tickets |
| Edit ticket content | Own open tickets | No | Any ticket |
| Assign/reassign/unassign | No | No | Yes |
| Change status | No | Assigned tickets | Any ticket |
| Change priority | No | Assigned tickets | Any ticket |
| Read/post messages | Own tickets | Assigned tickets | Any ticket |
| Read/write internal notes | No | Assigned tickets | Any ticket |
| Read/list public attachments | Own tickets | Assigned tickets | Any ticket |
| Upload public attachments | Own non-closed tickets | Assigned non-closed tickets | Any non-closed ticket |
| Delete public attachments | Own uploads (not closed) | Own uploads (not closed) | Any (not closed) |
| Read internal-note attachments | No | Assigned tickets | Any ticket |
| Upload internal-note attachments | No | Assigned tickets | Any ticket |
| Delete internal-note attachments | No | Own uploads only | Any (not closed) |
| Read activity timeline | Own tickets (public events) | Assigned tickets (all events) | Any ticket (all events) |
| Read/mark own notifications | Own inbox | Own inbox | Own inbox |
| View dashboard overview/trends/distribution | Own tickets | Assigned tickets | All tickets |
| View agent performance | No | Self only | All agents |
| View customer insights | No | No | Yes |
| List users | No | No | Yes |

- Public registration always creates a **Customer** account.
- There is no user-management API yet. `python -m app.create_admin` creates the
  initial administrator. Agent and additional admin accounts must be provisioned
  as an operational database/script step.
- Every API endpoint except `GET /api/v1/health`, `GET /api/v1/ready`,
  `POST /api/v1/auth/register` and `POST /api/v1/auth/login` requires
  `Authorization: Bearer <access_token>`.
- An inaccessible ticket returns **404**, not 403, so ticket existence is not
  disclosed across visibility scopes.

## Ticket lifecycle

Statuses: `open`, `in_progress`, `pending`, `resolved`, `closed`.

Allowed transitions:

| From | To |
| --- | --- |
| `open` | `in_progress` |
| `in_progress` | `pending`, `resolved` |
| `pending` | `in_progress`, `resolved` |
| `resolved` | `closed`, `in_progress` (reopen) |
| `closed` | none (terminal) |

Lifecycle rules:

- Resolving a ticket sets `resolved_at`; closing it sets `closed_at` and keeps
  `resolved_at`.
- Reopening a resolved ticket (`resolved` -> `in_progress`) clears both
  `resolved_at` and `closed_at`.
- Closed tickets reject every staff status change with **409 Conflict**.
- Customers may edit ticket content only while the ticket is `open`.
  Once staff move it to any other status, a customer edit returns
  **409 Conflict**.
- Admins may edit ticket content regardless of status. Agents may not edit
  ticket content.
- Priority changes are independent of the lifecycle and preserve status,
  assignment, `resolved_at` and `closed_at`. Staff may change priority on
  resolved or closed tickets.
- Assignment does not change status, priority, content, `resolved_at` or
  `closed_at` (only `updated_at` is refreshed). Only active users with the
  `agent` role can be assigned; `assigned_agent_id: null` unassigns a ticket.

## Setup (Windows PowerShell)

Python 3.14 is required; the runtime lock is compiled for 3.14 and earlier
versions are not supported.

```powershell
py -3.14 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set `ENVIRONMENT` in `.env` (required; use `development` locally). Put the
generated value in `SECRET_KEY` inside `.env`. Do not commit `.env`.
For staging and production, use `ENVIRONMENT=production` or
`ENVIRONMENT=staging`, set `DEBUG=False`, and configure a PostgreSQL
`DATABASE_URL` and `REDIS_URL`; see the production checklist below.

### Environment and secret configuration

`ENVIRONMENT` is required and accepts `development`, `test`, `staging` or
`production`. It has no default, so the application fails at startup if it is
missing or invalid. `.env` is loaded from the project root, independent of the
current working directory; real environment variables take precedence.

`SECRET_KEY` is required, must be at least 32 characters and must not be a known
placeholder such as the value shipped in `.env.example`. Startup validation
rejects placeholders and short keys. The `SECRET_KEY` value is masked in
settings representations and is not included in configuration validation
errors.

Production configuration checklist:

- Set `ENVIRONMENT=production` (or `staging`).
- Set `DEBUG=False`.
- Generate a unique `SECRET_KEY` of at least 32 characters and keep it out of
  source control.
- Set an explicit PostgreSQL `DATABASE_URL`, for example
  `postgresql+psycopg://resolvex:CHANGE_ME@localhost:5432/resolvex`.
  SQLite URLs are rejected in staging and production.
- Set an explicit `REDIS_URL` using `redis://` or `rediss://`. Staging and
  production require Redis for shared authentication rate-limit state, must
  pass a `PING` at application startup, and reject startup if Redis is
  unavailable. Keep Redis credentials out of source control and logs.
- Use only `HS256`, `HS384` or `HS512` for `ALGORITHM`, with
  `ACCESS_TOKEN_EXPIRE_MINUTES` greater than zero.
- Keep `JWT_ISSUER=resolvex` and `JWT_AUDIENCE=resolvex-api` consistent across
  all instances of the same deployment.
- Rotating `SECRET_KEY` invalidates all existing access tokens, so users must
  sign in again.
- Existing tokens issued before this release lack the required `iss`, `aud`,
  `jti` and `typ` claims and are rejected. This is a hard cutover: after
  deployment every user must log in again to receive a new token.
- Use `/api/v1/health` for liveness and `/api/v1/ready` for readiness in the
  container or orchestrator. The production image and full deployment
  procedure are documented in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

If you already have an older `.env` without `ENVIRONMENT`, add
`ENVIRONMENT=development` before starting the application locally.

Attachment settings:

```dotenv
# local (default) or supabase. The supabase backend requires the
# SUPABASE_STORAGE_* settings from .env.example.
ATTACHMENT_STORAGE_BACKEND=local
# Private path for the local backend, outside app/ and any static mount.
ATTACHMENT_STORAGE_DIR=./storage/attachments
# Maximum upload size; the hard upper bound is 10 MiB (10485760 bytes).
ATTACHMENT_MAX_SIZE_BYTES=10485760
```

The local storage directory is ignored by Git. Keep it outside any web server
static root. For production, use a dedicated private volume (local backend) or
a private Supabase Storage bucket (`ATTACHMENT_STORAGE_BACKEND=supabase` with
`SUPABASE_STORAGE_BUCKET_NAME`, `SUPABASE_STORAGE_ENDPOINT_URL`,
`SUPABASE_STORAGE_REGION`, `SUPABASE_STORAGE_ACCESS_KEY_ID` and
`SUPABASE_STORAGE_SECRET_ACCESS_KEY`). The Supabase backend is required on
hosts with an ephemeral filesystem such as Render Free. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#supabase-storage-deployment) for bucket
privacy, credential, backup, migration, quota and smoke-test requirements.

### HTTP request limits and security headers

- `MAX_REQUEST_BODY_SIZE_BYTES` defaults to **1 MiB** and caps the total JSON or
  form request body at the ASGI layer. The application rejects oversized
  requests with **413** before endpoint authentication.
- Both attachment upload routes override the global cap to
  `ATTACHMENT_MAX_SIZE_BYTES + 64 KiB` to allow for multipart boundaries and
  headers. The attachment service still enforces the 10 MiB file limit and
  returns its existing 413 response for a file that is one byte over the limit.
- A request with a known `Content-Length` above the cap is rejected before the
  body is read. Chunked requests without `Content-Length` are counted while the
  endpoint reads the body and are rejected once the cumulative size exceeds the
  cap. An endpoint that does not read a request body cannot apply the
  application-level check, so a reverse-proxy body limit is still recommended.
- Every HTTP response from application middleware includes
  `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and
  `Referrer-Policy: no-referrer`. Attachment downloads keep their additional
  `Content-Security-Policy`, `Cache-Control: private, no-store` and
  `Cross-Origin-Resource-Policy: same-origin` headers.
- Set `HSTS_MAX_AGE_SECONDS` only when the API is served exclusively over
  HTTPS; it is disabled by default. Example for one year:
  `HSTS_MAX_AGE_SECONDS=31536000`.
- Validation errors return **422** without the submitted `input` values, so
  passwords and other user-provided values are not echoed back.
- In `ENVIRONMENT=production`, `/docs`, `/redoc` and `/openapi.json` are
  disabled. They remain available in development and test.
- Configure a request-body limit at the reverse proxy as well (for example
  nginx `client_max_body_size`, Caddy request-body limits, or the equivalent).
  This provides defense in depth for chunked or unread request bodies.

```dotenv
MAX_REQUEST_BODY_SIZE_BYTES=1048576
# HSTS_MAX_AGE_SECONDS=31536000
```


### Database configuration

SQLite remains the default for development and test. PostgreSQL 17 is required
for staging and production and is supported through the `psycopg` driver
included in the runtime lock:

```dotenv
DATABASE_URL=postgresql+psycopg://resolvex:CHANGE_ME@localhost:5432/resolvex
```

The PostgreSQL engine uses a 5-connection pool with 10 overflow connections, a
30-second pool wait, a 1-hour recycle interval, pre-ping, and UTC sessions. Each
worker can therefore use up to 15 database connections; size PostgreSQL and
`WEB_CONCURRENCY` together as described in
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). The SQLite engine enables WAL
journaling, a 5-second busy timeout and foreign-key enforcement. To run the
test suite against PostgreSQL, point
`TEST_DATABASE_URL` at a disposable database:

```powershell
$env:TEST_DATABASE_URL="postgresql+psycopg://resolvex:CHANGE_ME@localhost:5432/resolvex_test"
pytest -q
```

Tests create and drop their tables, so the target database must be dedicated to
the test run. Without `TEST_DATABASE_URL`, the suite uses in-memory SQLite. The
test suite sets `ENVIRONMENT=test`, a test-only secret and `DATABASE_URL` from
`TEST_DATABASE_URL` before importing the application, so it does not depend on
your local `.env`.

### Authentication rate limiting and Redis

Authentication endpoints use fixed-window rate limiting with these defaults:

| Endpoint | Bucket | Limit | Window |
|---|---|---:|---:|
| `POST /api/v1/auth/login` | Per client IP (all attempts) | 20 | 900 seconds |
| `POST /api/v1/auth/login` | Per normalized account (failed attempts) | 10 | 900 seconds |
| `POST /api/v1/auth/register` | Per client IP (all attempts) | 5 | 3600 seconds |

- Limits and windows are configurable through
  `LOGIN_RATE_LIMIT_IP_ATTEMPTS`, `LOGIN_RATE_LIMIT_IP_WINDOW_SECONDS`,
  `LOGIN_RATE_LIMIT_ACCOUNT_ATTEMPTS`,
  `LOGIN_RATE_LIMIT_ACCOUNT_WINDOW_SECONDS`,
  `REGISTER_RATE_LIMIT_IP_ATTEMPTS` and
  `REGISTER_RATE_LIMIT_IP_WINDOW_SECONDS`. All must be positive integers.
- Failed login attempts are counted for both existing and unknown accounts.
  Account identifiers are normalized and hashed before storage in Redis, so raw
  email addresses are not used as Redis keys.
- Rate-limited requests return **429** with a generic detail and a positive
  `Retry-After` header. If the shared Redis backend fails at runtime, staging
  and production fail closed with a generic **503** response.
- Development and test use a thread-safe in-memory limiter by default. Setting
  `REDIS_URL` explicitly in development/test enables the Redis backend for
  local testing.
- Staging and production require `REDIS_URL` and ping Redis during application
  startup; startup fails if Redis is unavailable. The client is closed during
  application shutdown. Redis URLs are stored as secrets and are never logged.
- Login performs a dummy Argon2 verification for unknown accounts so unknown
  email and incorrect password responses are identical with no early
  short-circuit. Inactive accounts still return **403** only after valid
  credentials.

Redis configuration:

```dotenv
REDIS_URL=rediss://resolvex:CHANGE_ME@redis.example:6380/0
LOGIN_RATE_LIMIT_IP_ATTEMPTS=20
LOGIN_RATE_LIMIT_IP_WINDOW_SECONDS=900
LOGIN_RATE_LIMIT_ACCOUNT_ATTEMPTS=10
LOGIN_RATE_LIMIT_ACCOUNT_WINDOW_SECONDS=900
REGISTER_RATE_LIMIT_IP_ATTEMPTS=5
REGISTER_RATE_LIMIT_IP_WINDOW_SECONDS=3600
```

#### Client IP and trusted proxies

Rate limiting uses the ASGI client's resolved IP address (`request.client.host`)
and does not trust arbitrary `X-Forwarded-For` headers. When the API runs behind
a reverse proxy, configure Uvicorn's trusted-proxy support so it rewrites the
ASGI client address only for known proxies, for example:

```powershell
uvicorn app.main:app --proxy-headers --forwarded-allow-ips="10.0.0.10"
```

Replace the example with the actual reverse-proxy address or network. Do not
use `--forwarded-allow-ips="*"` on an internet-facing service. No application
setting trusts arbitrary forwarding headers or guesses production proxy
addresses.

### JWT hardening

New access tokens contain `sub`, `iat`, `exp`, `iss`, `aud`, `jti` and `typ`,
with the JWT header `typ=JWT`. Defaults are `JWT_ISSUER=resolvex` and
`JWT_AUDIENCE=resolvex-api`; `jti` is a unique UUID per token and payload `typ`
must be `access`.

Token verification requires every listed claim, checks the signature and the
configured algorithm allowlist, verifies issuer and audience, requires payload
`typ=access` and a valid UUID `jti`, and preserves expiry, subject and active
user checks. Missing, malformed, partial, tampered or expired tokens receive
the existing generic **401** response. Role authorization remains driven by the
current database user record.

This release uses a hard cutover with no legacy grace period and no token
revocation/denylist store. Tokens issued before deployment that lack the new
claims are rejected, so all users must log in again after deployment.

Run migrations and start the API:

```powershell
alembic upgrade head
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs (development and test only; disabled in production).

The `ticket_categories` table is seeded by the Phase 2 migration with
`General`, `Technical Support`, `Billing` and `Account Issues`. Tickets can only
reference an existing active category.

## Production deployment (Docker)

The production image is based on Python 3.14 slim, runs as non-root UID/GID
`10001`, installs only the hashed `requirements.txt` and serves with
configurable Uvicorn workers and trusted proxy headers. The listener defaults to
port `8000` for local Docker, but both `CMD` and `HEALTHCHECK` honor `$PORT`,
so a host such as Render can inject its own port (`10000` by default). Build
and run it from the repository root:

```sh
docker build --tag resolvex:4.1 .
docker run --detach --name resolvex \
  --publish 8000:8000 \
  --env-file /etc/resolvex/resolvex.env \
  --volume resolvex-attachments:/data/attachments \
  resolvex:4.1
```

Use `/api/v1/health` for liveness and `/api/v1/ready` for readiness. Production
disables `/docs`, `/redoc` and `/openapi.json`. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for required environment variables
(including one-off migration jobs), local volume permissions, Supabase Storage
bucket and credential setup, reverse-proxy and request-size alignment, worker
sizing and the approximately 15 database connections per worker, migrations,
PostgreSQL and attachment backup/restore, rollback guidance and common
operational failures.

Render runs the same image as a Docker web service bound to its injected
`PORT`. Because Render's filesystem is ephemeral, configure
`ATTACHMENT_STORAGE_BACKEND=supabase` with a private Supabase Storage bucket
rather than a local attachment volume, and use `WEB_CONCURRENCY=1` and
`FORWARDED_ALLOW_IPS=*` on the Free plan. Render Free is suitable for
evaluation and staging only: free Postgres expires after 30 days, free Key
Value is in-memory, services spin down after idle periods, and instance hours,
bandwidth and outbound traffic are limited. Verify current provider quotas and
payment-method/overage terms before deploying; the step-by-step Render and
Supabase guides are in
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#render-deployment).

## Development dependencies and tooling

Runtime dependencies are pinned in `requirements.txt`. Development and test
dependencies are pinned in `requirements-dev.txt`, which also includes the
runtime lock. To work on the project:

```powershell
pip install -r requirements-dev.txt
pre-commit install
```

`requirements.in` and `requirements-dev.in` are the source dependency lists.
Regenerate both hashed, cross-platform locks with uv 0.13.15:

```powershell
uv pip compile requirements.in --universal --generate-hashes --python-version 3.14 --output-file requirements.txt
uv pip compile requirements-dev.in --universal --generate-hashes --python-version 3.14 --output-file requirements-dev.txt
```

Quality checks:

```powershell
ruff check .
ruff format --check .
mypy app
bandit -c pyproject.toml -q -r app
pip-audit --strict --require-hashes -r requirements.txt
pre-commit run --all-files
```

The pre-commit configuration runs Ruff and Bandit on every commit, mypy before
a push, and pip-audit in the manual stage:

```powershell
pre-commit run mypy --hook-stage pre-push --all-files
pre-commit run pip-audit --hook-stage manual --all-files
```

Migrations are excluded from Ruff, mypy and Bandit because they are historical,
generated schema revisions.

## Create an initial admin

```powershell
python -m app.create_admin
```

The script prompts for name, email and password. Keep the admin credentials secure.

## Tests

Install the development lock first (`pip install -r requirements-dev.txt`), then:

```powershell
pytest -q
```

The Redis rate-limiter integration tests execute the real Lua script against a
server configured by `TEST_REDIS_URL` and skip when it is unset. CI provides a
Redis service; locally, point it at a disposable Redis database:

```powershell
$env:TEST_REDIS_URL = "redis://localhost:6379/0"
pytest tests/test_rate_limit_redis.py -q
```

The integration tests use unique `test:rate-limit:*` keys and delete them
afterwards.

The suite currently contains 684 tests covering authentication, role visibility,
creation, editing, assignment, lifecycle transitions, priority updates, search,
filters, sorting, pagination, ticket conversations, internal notes, attachments,
activity timeline, dashboard aggregates and metrics, invalid input, database
constraints and complete end-to-end workflows.

Coverage reporting is not part of the default dependencies. If `pytest-cov` is
installed in the environment, run:

```powershell
pytest --cov=app --cov-report=term-missing
```

## Migration checks

```powershell
alembic current
alembic check
```

`alembic check` should report no new upgrade operations.

## API endpoints

### Health

- `GET /api/v1/health` — public liveness; returns `{"status": "healthy", ...}`
  without touching PostgreSQL or Redis.
- `GET /api/v1/ready` — public readiness; checks database connectivity and
  Redis availability. Returns **200** when both are healthy and **503**
  otherwise. The response contains only fixed status values and never exposes
  exception details or secrets.

### Authentication

- `POST /api/v1/auth/register` — public.
  - Body: `full_name` (2-120 chars), `email`, `password` (8-128 chars).
  - Creates a Customer only. Returns **201** with the user.
  - **409** if the email already exists; **422** for invalid input.
- `POST /api/v1/auth/login` — public OAuth2 password form
  (`username` = email, `password` = password).
  - **200**: `{"access_token": "...", "token_type": "bearer"}`.
  - **401** for invalid credentials; **403** for an inactive account;
    **429** with `Retry-After` when rate-limited; **503** if Redis-backed rate
    limiting is unavailable.
- `GET /api/v1/auth/me` — authenticated.
  - **200** with the current user; **401** for a missing, invalid, expired,
    malformed or inactive-user token.

User responses contain `id`, `full_name`, `email`, `role`, `is_active`,
`created_at` and `updated_at`. Password hashes are never returned.

### Users (Admin only)

- `GET /api/v1/users` — **200** with all users.
- `GET /api/v1/users/{user_id}` — **200** with one user; **404** if missing.
- Non-admins receive **403**.

### Tickets

Ticket responses contain `id`, `ticket_number`, `title`, `description`,
`status`, `priority`, `category_id`, `customer_id`, `assigned_agent_id`,
`created_at`, `updated_at`, `resolved_at` and `closed_at`. All timestamps are
UTC. Customer/agent details and credentials are not embedded in ticket responses.

- `POST /api/v1/tickets` — **Customer only**.
  - Body: `title` (1-200 chars), `description` (non-empty), `category_id`.
  - Server-owned fields (`customer_id`, `status`, `priority`, `ticket_number`,
    timestamps, `assigned_agent_id`) are rejected with **422**.
  - **201** with the ticket. **404** if the category does not exist;
    **422** if the category is inactive.
- `GET /api/v1/tickets` — authenticated; visibility is role-scoped:
  Customers see their own tickets, Agents see tickets assigned to them, Admins
  see all tickets.
  - Query parameters:
    - `search` — case-insensitive substring match on ticket number, title or
      description. `%` and `_` are treated literally; blank search is ignored.
    - `status` — `open`, `in_progress`, `pending`, `resolved` or `closed`.
    - `priority` — `low`, `medium`, `high` or `urgent`.
    - `category_id` — positive category ID.
    - `assigned_agent_id` — agent ID; `0` selects unassigned tickets.
    - `customer_id` — positive customer ID.
    - `date_from`, `date_to` — inclusive UTC dates matched against
      `created_at`; `date_to` must not be earlier than `date_from`.
    - `sort_by` — `created_at` (default), `updated_at` or `priority`.
    - `sort_order` — `asc` or `desc` (default `desc`).
    - `skip` — default `0`, minimum `0`.
    - `limit` — default `20`, minimum `1`, maximum `100`.
  - Filters combine with AND logic and never override role visibility.
    Customers may only pass their own `customer_id`; Agents may only pass their
    own non-zero `assigned_agent_id`. A cross-scope identity filter returns
    **403**. Other non-identity filters are safely intersected with visibility.
  - Default ordering is newest first. Sorting ties are broken by ticket ID for
    deterministic pagination.
  - Returns **200** with a list (possibly empty); **422** for invalid query
    values.
- `GET /api/v1/tickets/assigned?skip=0&limit=20` — **Agent only**.
  - Returns **200** with the agent's assigned tickets, newest first.
  - **403** for Customers/Admins; **422** for invalid pagination.
- `GET /api/v1/tickets/{ticket_id}` — authenticated.
  - **200** with the ticket if it is visible to the caller.
  - **404** if the ticket does not exist or is outside the caller's visibility.
  - **422** if `ticket_id` is not an integer.
- `PATCH /api/v1/tickets/{ticket_id}` — Customers and Admins only.
  - Body: at least one of `title`, `description`, `category_id`; explicit
    `null` and unknown fields are rejected with **422**.
  - Customers may edit only their own `open` tickets. Admins may edit any
    ticket, including resolved and closed tickets. Agents receive **403**.
  - **200** with the updated ticket; **404** if missing/not visible or the new
    category does not exist; **409** when a customer edits a non-open ticket;
    **422** for invalid input or an inactive category.
- `PATCH /api/v1/tickets/{ticket_id}/assign` — **Admin only**.
  - Body: `assigned_agent_id` — positive user ID, or `null` to unassign.
  - The target user must exist, have the `agent` role and be active.
  - **200** with the ticket. **404** if the ticket or target user is missing;
    **422** if the target is not an active Agent or the payload is malformed.
  - Reassignment replaces the current assignee. Assignment does not alter
    status, priority, content, `resolved_at` or `closed_at`; only `updated_at`
    is refreshed.
- `PATCH /api/v1/tickets/{ticket_id}/status` — Admins and Agents.
  - Body: `status` — one of the five documented statuses.
  - Admins may act on any ticket; Agents only on tickets assigned to them.
  - Only transitions in the lifecycle table above are accepted.
  - **200** with the ticket; **403** for Customers; **404** if missing or not
    visible to the Agent; **409** for an invalid/terminal transition;
    **422** for a malformed status value.
- `PATCH /api/v1/tickets/{ticket_id}/priority` — Admins and Agents.
  - Body: `priority` — `low`, `medium`, `high` or `urgent`.
  - Admins may act on any ticket; Agents only on tickets assigned to them.
  - **200** with the ticket; **403** for Customers; **404** if missing or not
    visible to the Agent; **422** for a malformed priority value.
  - Priority changes preserve status, assignment and lifecycle timestamps,
    including on closed tickets.
- `POST /api/v1/tickets/{ticket_id}/messages` — authenticated.
  - Body: `body` (trimmed, 1-5000 characters); unknown fields are rejected
    with **422**.
  - The authenticated user is always recorded as the author.
  - Customers may post on their own tickets, Agents on assigned tickets and
    Admins on any ticket. Invisible tickets return **404**.
  - Closed tickets return **409**; posting also refreshes the ticket's
    `updated_at`.
  - **201** with the message.
- `GET /api/v1/tickets/{ticket_id}/messages?skip=0&limit=20` — authenticated.
  - Uses the same ticket visibility rules as ticket detail.
  - Returns messages oldest first, with `created_at` and ID as a stable
    tie-breaker.
  - Response messages contain `id`, `ticket_id`, `body`, `created_at` and a
    minimal `author` object with `id`, `full_name` and `role`.
  - **200** with a list (possibly empty); **404** for missing/invisible tickets;
    **422** for invalid pagination.
- `POST /api/v1/tickets/{ticket_id}/internal-notes` — Admins and Agents only.
  - Body: `body` (trimmed, 1-5000 characters); unknown or server-owned fields
    are rejected with **422**.
  - Admins may write on any ticket; Agents only on tickets assigned to them.
  - Notes are allowed on tickets in any status, including `resolved` and
    `closed`, and never change the parent ticket's `updated_at`.
  - Customers receive **403**; unassigned tickets and tickets assigned to
    another Agent return **404**.
  - **201** with the note.
- `GET /api/v1/tickets/{ticket_id}/internal-notes?skip=0&limit=20` — Admins and
  Agents only.
  - Uses the same staff visibility rules as note creation.
  - Returns notes oldest first, with `created_at` and ID as a stable tie-breaker.
  - Response notes contain `id`, `ticket_id`, `body`, `created_at` and a minimal
    `author` object with `id`, `full_name` and `role`.
  - **200** with a list (possibly empty); **403** for Customers; **404** for
    missing or invisible tickets; **422** for invalid pagination.
  - Internal notes are never included in public message or ticket responses.

### Ticket activity timeline

Activity responses contain `id`, `ticket_id`, `event_type`, `visibility`,
`actor`, `details`, `is_backfilled` and `created_at`. Metadata contains only
allowlisted IDs and enum values; message bodies, note text, attachment
filenames, storage keys, paths, checksums and credentials are never stored in
activity records.

- `GET /api/v1/tickets/{ticket_id}/activity?skip=0&limit=20` — authenticated.
  - Uses the same ticket visibility rules as ticket detail: Customers see their
    own tickets, Agents see assigned tickets and Admins see any ticket.
  - Inaccessible or missing tickets return **404**; activity is read-only and
    has no create, update or delete endpoints.
  - Returns events oldest first using `(created_at, id)` as a stable
    tie-breaker. `skip` defaults to `0`; `limit` defaults to `20` and is capped
    at `100`.
  - Customers receive only `public` events. Agents and Admins receive all
    events on visible tickets.
  - Customer-visible lifecycle events performed by staff display the actor as
    `{"id": null, "full_name": "Support team", "role": "<staff role>"}`.
  - Internal-note and internal-attachment events, together with assignment
    history, are `internal` and are filtered at the database-query level before
    pagination for Customers.
  - **200** with a list (possibly empty); **401** for unauthenticated or
    inactive users; **404** for missing/invisible tickets; **422** for invalid
    pagination.

Activity event types are `ticket_created`, `status_changed`,
`priority_changed`, `assignment_changed`, `public_message_created`,
`internal_note_created`, `public_attachment_uploaded`,
`public_attachment_deleted`, `internal_attachment_uploaded` and
`internal_attachment_deleted`. Failed and no-op operations do not create
events. Activity is created in the same database transaction as the operation
it records; activity insertion failure rolls the operation back.

The activity table is not backfilled. Historical tickets created before this
feature was deployed do not have a complete timeline; activity starts at
deployment.

### Notifications

Notifications are **in-app only**. They are persisted in the database and
retrieved through the REST API; there are no WebSocket, email, push or
background-worker deliveries. Clients can poll the unread-count endpoint.

Notification responses contain `id`, `ticket_id`, `ticket_number`,
`ticket_title`, `event_type`, a minimal `actor` object (`id`, `full_name`,
`role`), `is_read`, `read_at` and `created_at`. Message bodies, internal-note
text, attachment filenames, storage keys, checksums and internal activity
details are never included. Customer-facing notifications mask
staff actors as `{"id": null, "full_name": "Support team", "role": "<role>"}`.

Notifications are generated for:

- `ticket_created` — all active admins.
- `assignment_changed` — the newly assigned active agent.
- `public_message_created` — the customer for staff replies; the assigned agent
  for customer messages, or active admins when the ticket is unassigned or the
  assigned agent is inactive. Admin replies also notify the assigned agent. The
  author is never notified.
- `status_changed` — the customer, plus the assigned agent when an admin
  performs the change.
- `internal_note_created` — active admins and the assigned agent, excluding the
  author. Customers never receive internal-note notifications.
- `public_attachment_uploaded` — the counterpart for standalone attachments.
  Attachments linked to a public message do not create a second notification.

Priority changes, ticket content edits, attachment deletions and internal
attachments do not create notifications.

- `GET /api/v1/notifications` — authenticated.
  - Returns only the caller's own visible notifications, newest first using
    `(activity.created_at, activity.id)` as a stable tie-breaker.
  - Query parameters:
    - `is_read` — `true` or `false`.
    - `ticket_id` — positive ticket ID.
    - `event_type` — `ticket_created`, `assignment_changed`,
      `public_message_created`, `status_changed`, `internal_note_created` or
      `public_attachment_uploaded`.
    - `skip` — default `0`, minimum `0`.
    - `limit` — default `20`, minimum `1`, maximum `100`.
  - Current ticket visibility is rechecked on every request. Agents lose access
    to notifications for tickets they are no longer assigned to. Customers see
    only public underlying activity.
  - **200** with a list (possibly empty); **401** for unauthenticated or
    inactive users; **422** for invalid query values.
- `GET /api/v1/notifications/unread-count` — authenticated.
  - Returns `{"unread_count": N}` for the caller's currently visible unread
    notifications.
- `PATCH /api/v1/notifications/{notification_id}/read` — authenticated.
  - Marks one visible notification read. Repeating the request is idempotent
    and preserves the original `read_at`.
  - **200** with the notification; **404** if the notification does not exist,
    belongs to another user, or is no longer visible.
- `PATCH /api/v1/notifications/read-all` — authenticated.
  - Marks all currently visible unread notifications for the caller as read.
  - **200** with `{"updated": N}`.
- Notification creation is part of the same database transaction as the ticket
  operation and activity record. A notification failure rolls the operation
  back. Notification rows are protected by a unique
  `(recipient_id, activity_id)` constraint.
- The notification table is **not backfilled**. Existing historical activity
  does not generate notifications; notification history starts at deployment.
- There is no notification creation, content update, deletion, mark-unread or
  cross-user inbox endpoint.

### Dashboard

All dashboard endpoints are read-only, require a valid bearer token and return
aggregate data only. They never return ticket descriptions, message bodies,
attachment metadata, internal-note text or customer identities. Agent performance
exposes only `agent_id`, `full_name` and `is_active`; customer insights expose no
customer names, emails or IDs.

Ticket metrics count tickets whose `created_at` falls in the inclusive UTC date
range. If `date_from` and `date_to` are omitted, the overview, distribution,
agent and customer endpoints use all time. `date_to` earlier than `date_from`
returns **422**. Invalid dates return **422**.

- `GET /api/v1/dashboard/overview` — Admins, Agents and Customers.
  - Optional `date_from`, `date_to`.
  - Returns `period`, current status counts, total tickets, assigned/unassigned
    workload counts, `average_resolution_seconds` and
    `resolved_tickets_measured`.
  - `unassigned_active_tickets` counts only `open`, `in_progress` and `pending`.
  - `average_resolution_seconds` uses `resolved_at - created_at` for measurable
    resolved/closed tickets, ignores negative durations and is `null` when no
    ticket is measurable.
  - Visibility follows the normal ticket matrix: Customers see their own
    tickets, Agents see assigned tickets and Admins see all tickets.
- `GET /api/v1/dashboard/trends` — Admins, Agents and Customers.
  - Optional `date_from`, `date_to`; `interval` is `day` (default) or `week`.
  - Defaults to the last 30 UTC calendar days. If only `date_to` is supplied,
    `date_from` is 29 days earlier; if only `date_from` is supplied, `date_to`
    is today in UTC.
  - Returns zero-filled, ordered `points` with `period_start`, `period_end`,
    `tickets_created` and `tickets_resolved`.
  - `tickets_created` is counted by `created_at`; `tickets_resolved` is counted
    by the current `resolved_at`, so a ticket created earlier may appear in a
    later resolution bucket.
  - Weekly buckets use ISO weeks, Monday through Sunday, with partial first and
    last buckets clipped to the requested range.
  - Ranges longer than **366 days** return **422**.
- `GET /api/v1/dashboard/distribution` — Admins, Agents and Customers.
  - Optional `date_from`, `date_to`.
  - Returns current status, priority and category distributions for the period's
    ticket cohort.
  - Every status and priority value is returned, and every category is returned,
    including zero-count rows, with deterministic ordering.
  - Visibility is applied before grouping.
- `GET /api/v1/dashboard/agents` — Admins and Agents.
  - Optional `date_from`, `date_to`, `agent_id`, `skip` and `limit`.
  - Admins see all agents, including inactive and zero-ticket agents; Agents see
    only their own row. An Agent requesting another `agent_id` receives **403**.
  - `skip` defaults to `0`; `limit` defaults to `20` and is capped at `100`.
  - Counts are for tickets created in the period that are currently assigned to
    the agent. `resolved_tickets` means the assigned ticket has `resolved_at`
    set; it is not proof that the agent performed the resolution.
  - `active_assigned_tickets` covers `open`, `in_progress` and `pending`.
  - Default ordering is `assigned_tickets` descending, then `agent_id` ascending.
- `GET /api/v1/dashboard/customers` — **Admin only**; Agents and Customers
  receive **403**.
  - Optional `date_from`, `date_to`.
  - Returns customer snapshot counts, new customers by `users.created_at`, ticket
    and repeat-customer counts for the period, customers with active period
    tickets, average tickets per customer and public-message counts split by
    author role.
  - `total_customers` includes inactive customers; `active_customers` is the
    active snapshot.
  - `repeat_customers` means at least two period tickets, not all-time returning
    customers. `average_tickets_per_customer` is `null` when no customer has a
    period ticket.
  - Public-message counts use `ticket_messages.created_at` in the period, include
    Customer and staff messages, and exclude internal notes.
  - No customer names, emails, IDs, ticket content, message bodies or internal
    notes are returned.

Dashboard data limitations:

- Status, priority and category distributions are current snapshots, not the
  values at ticket creation.
- Resolution time is available only for currently resolved/closed tickets.
  Reopening clears `resolved_at`, so only the latest resolution is measured.
- Agent counts reflect current assignment, not assignment history or resolver
  identity.
- Activity and notification tables are not backfilled and are not used for
  historical dashboard KPIs.

### Public ticket attachments

Public attachment responses contain `id`, `ticket_id`, `message_id`,
`original_filename`, `content_type`, `size_bytes`, `created_at` and a minimal
`uploaded_by` object (`id`, `full_name`, `role`). Storage keys and filesystem
paths are never returned.

- `POST /api/v1/tickets/{ticket_id}/attachments` — authenticated.
  - `multipart/form-data` field `file`; optional form field `message_id` to link
    the attachment to a public message on the same ticket.
  - Uses normal ticket visibility: Customers on their own tickets, Agents on
    assigned tickets, Admins on any ticket.
  - Public uploads are rejected with **409** on closed tickets and refresh the
    ticket's `updated_at`.
  - **201** with metadata.
- `GET /api/v1/tickets/{ticket_id}/attachments?skip=0&limit=20` — authenticated.
  - Lists public attachments oldest first. Optional `message_id` filters to one
    public message.
  - **200** with a list; **404** for missing/invisible tickets; **422** for
    invalid pagination.
- `GET /api/v1/tickets/{ticket_id}/attachments/{attachment_id}/download` —
  authenticated.
  - **200** streams the file as `Content-Disposition: attachment` with
    `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store` and a
    restrictive content security policy.
  - **404** for a missing attachment, an attachment linked to another ticket, or
    an inaccessible ticket. Downloads remain available after a ticket is closed.
- `DELETE /api/v1/tickets/{ticket_id}/attachments/{attachment_id}` — uploader or
  Admin.
  - **204** on success; **403** for a different non-admin uploader; **409** on a
    closed ticket; **404** for a missing/mismatched attachment or ticket.

### Internal-note attachments

Internal-note attachment responses contain `id`, `internal_note_id`,
`original_filename`, `content_type`, `size_bytes`, `created_at` and a minimal
`uploaded_by` object. They are stored separately from public attachments and
are never listed or downloaded through public attachment endpoints.

- `POST /api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments` —
  Admins and Agents only.
  - `multipart/form-data` field `file`.
  - Admins may upload on any ticket; Agents only on assigned tickets. The note
    must belong to the ticket.
  - Internal uploads are allowed on closed tickets and never change the parent
    ticket's `updated_at`.
  - **201** with metadata; **403** for Customers; **404** for invisible tickets,
    mismatched notes, or unassigned Agents.
- `GET /api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments` —
  Admins and Agents only.
  - **200** with a list; **403** for Customers; **404** for invisible tickets or
    mismatched notes.
- `GET /api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}/download`
  — Admins and Agents only.
  - Uses the same private download headers as public attachments.
  - **403** for Customers; **404** for invisible tickets or mismatched notes.
- `DELETE /api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}`
  — uploader or Admin.
  - **204** on success; **403** for other staff; **409** on a closed ticket;
    **404** for invisible tickets or mismatched notes.

### Attachment validation and limits

- Maximum size: **10 MiB**, enforced while reading the upload stream.
- Upload routes cap the total multipart request at the attachment limit plus
  64 KiB of overhead; the global JSON/form cap is 1 MiB by default.
- Zero-byte uploads are rejected.
- Allowed extensions: `.pdf`, `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.txt`,
  `.csv`, `.docx`, `.xlsx`.
- Content type is detected from file signatures and Office archive structure;
  the client `Content-Type` and filename are never trusted for type decisions.
- TXT and CSV uploads must be UTF-8 text without binary control characters.
- Executables, HTML, SVG/XML, archives, macro-enabled Office formats and
  extension/content mismatches are rejected with **415**.
- Uploads are written to a temporary file, validated, then atomically moved to
  private storage under `public/` or `internal/`. Files are stored by
  server-generated UUID keys and hashed with SHA-256.
- Filenames are sanitized against path traversal, control characters, CRLF,
  bidi characters, invalid display characters and header injection.
- Deletion removes database metadata first and the stored file after the
  transaction commits. If physical cleanup fails, the failure is logged and the
  orphaned file is never referenced or served again.

## Error status codes

- **401 Unauthorized** — missing, malformed, invalid, expired or inactive-user
  token.
- **403 Forbidden** — authenticated but the role or filter scope is not allowed,
  a Customer attempts to access internal notes, an Agent requests another
  agent's dashboard row, or a non-admin requests customer insights.
- **404 Not Found** — missing resource, a ticket outside the caller's
  visibility scope, an internal note requested by an unassigned Agent, or a
  notification that is missing, owned by another user, or no longer visible.
- **409 Conflict** — invalid ticket status transition, a customer editing a
  ticket that is no longer open, posting a message to a closed ticket,
  uploading/deleting a public attachment on a closed ticket, or deleting an
  internal-note attachment on a closed ticket.
- **413 Content Too Large** — the request body exceeds the global limit, or an
  attachment exceeds the configured maximum size.
- **415 Unsupported Media Type** — unsupported, mismatched or unsafe attachment
  content.
- **422 Unprocessable Content** — schema validation failure, invalid enum value,
  inactive category, invalid assignment target, invalid dashboard date range or
  a trend range longer than 366 days, or an empty attachment.

## Security notes

- Generate a unique `SECRET_KEY` of at least 32 characters for every
  environment and never commit `.env`.
- `ENVIRONMENT` is required. Staging and production reject `DEBUG=True`, weak or
  placeholder secrets, SQLite database URLs, and missing or invalid `REDIS_URL`
  values at startup.
- Authentication rate limiting protects login and registration with configurable
  per-IP and per-account fixed windows, generic **429** responses and positive
  `Retry-After` headers. Redis is required for shared state in staging and
  production; runtime Redis failures fail closed with a generic **503**.
- `REDIS_URL` is a secret, supports only `redis://` or `rediss://`, and its
  credentials are never logged. Account rate-limit keys hash normalized email
  addresses before storage.
- Login uses dummy Argon2 verification for unknown accounts so unknown-email and
  wrong-password responses are identical. Inactive accounts still return **403**
  only after valid credentials.
- Client IP rate limiting uses the ASGI client address and ignores arbitrary
  `X-Forwarded-For` headers; configure Uvicorn trusted proxies explicitly for
  deployments behind a reverse proxy.
- Access tokens include `iss`, `aud`, `jti` and `typ=access` plus the `JWT`
  header type, and all claims are required and validated. Legacy tokens without
  these claims are rejected at deployment; users must log in again.
- Passwords, access tokens, Redis credentials and raw email addresses are not
  written to application logs.
- If `.env` was previously tracked, untrack it (`git rm --cached .env`), rotate
  the secret and purge it from repository history before sharing the repository.
- If a secret key is exposed, rotate it immediately; all existing access tokens
  become invalid.
- Keep `DEBUG=False` in production.
- Baseline security headers are added to application responses; attachment
  downloads retain their stricter CSP, no-store and same-origin resource policy.
- Global and per-upload request-body limits reject oversized bodies with **413**
  before authentication. Keep the reverse-proxy body limit aligned with the
  application limits.
- HSTS is opt-in and must only be enabled for HTTPS-only deployments.
- Validation errors redact submitted `input` values from **422** responses.
- Production disables `/docs`, `/redoc` and `/openapi.json`.
- Ticket visibility is enforced in the service layer for listing, detail and all
  staff actions; agents cannot act on unassigned or another agent's tickets.
- Internal notes are staff-only and enforced in both the route dependency and
  the dedicated service; they are stored separately from public messages and
  are never exposed through customer-facing ticket or message responses.
- Activity metadata stores only allowlisted IDs and enum values. Internal
  activity is filtered for Customers at the query level, and staff actor names
  are masked as `Support team` in customer-facing activity responses.
- Notifications are recipient-scoped and rechecked against current ticket
  visibility on every read, unread-count and read-update operation. Admins
  cannot access another user's inbox. Internal-note and internal-attachment
  events never create customer notifications, and customer queries additionally
  require public underlying activity.
- Notification responses expose only ticket identity, event type, masked or
  permitted actor identity and read state. Message bodies, note text,
  attachment metadata and internal activity details are never returned.
- Dashboard aggregates apply ticket visibility and date filters inside the SQL
  query before grouping. Customer insights are admin-only and identity-free;
  agent performance exposes only the approved minimal identity fields.
- Search input is parameterised and LIKE wildcards are escaped; no raw SQL is
  built from user input.
