<div align="center">

# ResolveX

**Helpdesk & Ticket Management API**

A production-deployed, role-based support API for tickets, public conversations, staff-only internal notes, private attachments, activity timelines, notifications and operational analytics.

[![CI](https://github.com/Firoz671/ResolveX/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Firoz671/ResolveX/actions/workflows/ci.yml)
[![Python 3.14](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.168-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLAlchemy 2.0+](https://img.shields.io/badge/SQLAlchemy-2.0%2B-D71F00?logo=sqlalchemy&logoColor=white)](https://www.sqlalchemy.org/)
[![PostgreSQL 17](https://img.shields.io/badge/PostgreSQL-17-4169E1?logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![JWT](https://img.shields.io/badge/Auth-JWT-000000?logo=jsonwebtokens&logoColor=white)](#security)
[![Argon2](https://img.shields.io/badge/Passwords-Argon2-6F42C1)](#security)
[![Redis](https://img.shields.io/badge/Redis-rate%20limiting-DC382D?logo=redis&logoColor=white)](#security)
[![Docker](https://img.shields.io/badge/Docker-non--root-2496ED?logo=docker&logoColor=white)](#production-deployment)
[![Coverage](https://img.shields.io/badge/Coverage-80%25%2B-brightgreen)](#testing-and-ci)
[![Backend](https://img.shields.io/badge/Backend-Phases%20I%E2%80%93V-success)](#current-status)

[Live API](https://resolvex-api-ui9h.onrender.com) · [Health](https://resolvex-api-ui9h.onrender.com/api/v1/health) · [Readiness](https://resolvex-api-ui9h.onrender.com/api/v1/ready) · [Deployment Guide](docs/DEPLOYMENT.md) · [Repository](https://github.com/Firoz671/ResolveX)

</div>

---

## Table of Contents

| Section | Section |
| --- | --- |
| [Overview](#overview) | [Security](#security) |
| [Current Status](#current-status) | [Database and Migrations](#database-and-migrations) |
| [Feature Highlights](#feature-highlights) | [Testing and CI](#testing-and-ci) |
| [Technology Stack](#technology-stack) | [Production Deployment](#production-deployment) |
| [Architecture](#architecture) | [Local Setup](#local-setup) |
| [Roles and Permissions](#roles-and-permissions) | [Environment Configuration](#environment-configuration) |
| [Ticket Lifecycle](#ticket-lifecycle) | [Test and Code-Quality Commands](#test-and-code-quality-commands) |
| [Conversations and Internal Notes](#conversations-and-internal-notes) | [Project Structure](#project-structure) |
| [Attachments and Storage Security](#attachments-and-storage-security) | [API Reference](#api-reference) |
| [Activity Timeline and Notifications](#activity-timeline-and-notifications) | [Roadmap](#roadmap) |
| [Dashboards and Analytics](#dashboards-and-analytics) | [Documentation](#documentation) |

## Overview

ResolveX models a complete customer-support workflow through a single, role-aware REST API:

- **Customers** register, create tickets and participate in public conversations on their own tickets.
- **Agents** work through a queue of tickets assigned to them, with scoped access to conversations, internal notes and attachments.
- **Admins** manage assignment, the full ticket queue, user listing and cross-team analytics.
- **Staff-only collaboration** keeps internal notes and internal attachments completely separate from customer-facing responses.
- **Auditable workflows** record ticket activity and create recipient-scoped notifications in the same database transaction as the operation they describe.

The repository is **API-only**. A frontend is planned but is not implemented here. Interactive OpenAPI documentation is served at `/docs` outside production; production intentionally disables `/docs`, `/redoc` and `/openapi.json`.

## Current Status

| Area | Status |
| --- | --- |
| Backend | Phases I–V complete |
| Live API | Deployed on Render Free at <https://resolvex-api-ui9h.onrender.com> |
| Production database | PostgreSQL 17 on Neon Free; migrations completed through `0008_portable_constraints_and_role_check` |
| Production Redis | Upstash Free; readiness check reports Redis `ok` |
| Production attachment storage | Supabase Free Storage, private bucket |
| Production verification | API, database, Redis and attachment upload/download/delete smoke tests passed |
| Frontend | Planned; not implemented in this repository |
| CI | GitHub Actions with six jobs and an 80% coverage threshold |

The service is live and backed by managed free-tier services; the operational limits of those tiers are documented in [Production Deployment](#production-deployment).

## Feature Highlights

| Feature | What it provides |
| --- | --- |
| Authentication and RBAC | JWT access tokens, Argon2 password hashing and Admin, Agent and Customer roles |
| Ticket management | Creation, role-scoped listing and detail, editing, assignment, status, priority, search, filtering, sorting and pagination |
| Lifecycle enforcement | Explicit transition rules, `resolved_at`/`closed_at` tracking, reopen support and `409` on invalid transitions |
| Public conversations | Chronological, paginated customer-visible messages with minimal author information |
| Internal collaboration | Staff-only internal notes isolated from every customer-facing response |
| Public attachments | Validated ticket and message attachments with private downloads and uploader/Admin deletion rules |
| Internal attachments | Separate staff-only files linked to internal notes and stored under an `internal/` prefix |
| Activity timeline | Append-only audit trail with public/internal visibility and allowlisted metadata |
| Notifications | Recipient-scoped in-app notifications, unread counts and idempotent read state |
| Dashboards | Five read-only aggregate endpoints for overview, trends, distribution, agent performance and customer insights |
| Security controls | Redis-backed rate limiting, request-size limits, security headers, signature-based upload validation and production documentation lockdown |
| Delivery engineering | Non-root Docker image, Alembic migrations, six-job CI and an 80% coverage gate |

## Technology Stack

| Layer | Technology | Role |
| --- | --- | --- |
| Language | Python 3.14 | Runtime target for the application, tests and Docker image |
| API framework | FastAPI | HTTP routing, dependency injection and OpenAPI generation in non-production environments |
| ORM | SQLAlchemy 2.0+ | Typed ORM mappings and SQLAlchemy 2.0-style queries; runtime lock pins 2.1.10 |
| Validation and settings | Pydantic 2.x and pydantic-settings | Request/response schemas and fail-fast environment validation |
| Migrations | Alembic | Eight portable revisions through `0008_portable_constraints_and_role_check` |
| Development and test database | SQLite | In-memory for tests and WAL-enabled file databases for local development |
| Production database | PostgreSQL 17 | `psycopg` driver, UTC sessions and pooled connections |
| Authentication | PyJWT and pwdlib Argon2 | JWT access tokens and Argon2 password hashes |
| Rate limiting | Redis via redis-py 8.x | Shared fixed-window state; Upstash Free in production and an in-memory limiter in development/test |
| Attachment storage | Local filesystem or Supabase Storage | Private local storage or private S3-compatible object storage through `boto3` |
| HTTP server | Uvicorn | Configurable workers, proxy headers and port binding |
| Container | Docker | `python:3.14-slim`, non-root UID/GID `10001` and a hashed runtime lock |
| CI | GitHub Actions | Quality, Tests, Database, PostgreSQL, Docker and Security jobs |
| Quality and security tooling | Ruff, mypy, Bandit, pip-audit, pre-commit, pytest-cov and gitleaks | Static analysis, dependency auditing and secret scanning |
| Live deployment | Render Free, Neon Free, Upstash Free and Supabase Free Storage | Managed free-tier services for the API, database, Redis and attachment storage |

## Architecture

```mermaid
flowchart TB
    subgraph Clients["API clients"]
        C["Customer"]
        A["Agent"]
        AD["Admin"]
    end

    subgraph Render["Render Free - Docker web service"]
        API["ResolveX API<br/>FastAPI + Uvicorn<br/>non-root UID 10001"]
    end

    subgraph Managed["Managed production services"]
        PG[("PostgreSQL 17<br/>Neon Free")]
        RD[("Redis<br/>Upstash Free")]
        SB[("Private object storage<br/>Supabase Storage Free")]
    end

    C -->|"HTTPS + JWT"| API
    A -->|"HTTPS + JWT"| API
    AD -->|"HTTPS + JWT"| API
    API -->|"SQLAlchemy + psycopg"| PG
    API -->|"rate-limit state"| RD
    API -->|"private S3 API"| SB

    subgraph Local["Local development"]
        LAPI["FastAPI<br/>uvicorn --reload"]
        LDB[("SQLite")]
        LSTORE[("Private local files<br/>./storage/attachments")]
    end

    LAPI --> LDB
    LAPI --> LSTORE
```

A request follows the same path in every environment:

1. The client authenticates at `/api/v1/auth/login` and receives a JWT access token.
2. Middleware applies security headers and request-body limits before endpoint handling.
3. Dependencies validate the token, load the current active user and enforce the required role.
4. The service layer applies ticket visibility and business rules inside a database transaction.
5. SQLAlchemy persists changes to PostgreSQL; Redis holds shared rate-limit state; attachment bytes go to private storage.
6. Activity and notifications generated by a ticket operation are committed in the same transaction; if either write fails, the whole operation rolls back.

| Concern | Local development | Production |
| --- | --- | --- |
| Database | SQLite | PostgreSQL 17 on Neon Free |
| Redis | Optional; in-memory limiter by default | Upstash Free, required |
| Attachments | Private local directory | Private Supabase Storage bucket |
| API documentation | `/docs`, `/redoc`, `/openapi.json` enabled | Disabled |
| Runtime | `uvicorn --reload` | Docker on Render Free, non-root UID `10001` |

## Roles and Permissions

ResolveX has three roles:

- **Customer** — self-service requester. Can create tickets and participate in public conversations on their own tickets.
- **Agent** — support staff. Sees and acts only on tickets assigned to them.
- **Admin** — full operational access. Can assign tickets, act on any ticket, list users and view customer insights.

| Capability | Customer | Agent | Admin |
| --- | --- | --- | --- |
| Create tickets | Yes, for self | No | No |
| List/read tickets | Own tickets | Assigned tickets | All tickets |
| Edit ticket content | Own open tickets | No | Any ticket |
| Assign/reassign/unassign | No | No | Yes |
| Change status | No | Assigned tickets | Any ticket |
| Change priority | No | Assigned tickets | Any ticket |
| Read/post public messages | Own tickets | Assigned tickets | Any ticket |
| Read/write internal notes | No | Assigned tickets | Any ticket |
| Read/list public attachments | Own tickets | Assigned tickets | Any ticket |
| Upload public attachments | Own non-closed tickets | Assigned non-closed tickets | Any non-closed ticket |
| Delete public attachments | Own uploads, not closed | Own uploads, not closed | Any, not closed |
| Read internal-note attachments | No | Assigned tickets | Any ticket |
| Upload internal-note attachments | No | Assigned tickets | Any ticket |
| Delete internal-note attachments | No | Own uploads, not closed | Any, not closed |
| Read activity timeline | Own public events | Assigned tickets, all events | Any ticket, all events |
| Read/mark own notifications | Own inbox | Own inbox | Own inbox |
| View dashboard overview/trends/distribution | Own tickets | Assigned tickets | All tickets |
| View agent performance | No | Self only | All agents |
| View customer insights | No | No | Yes |
| List users | No | No | Yes |

Important access rules:

- Public registration always creates a **Customer** account.
- `python -m app.create_admin` creates the initial administrator. `python -m app.provision_accounts` provisions one fixed-role Admin and one fixed-role Agent in a single transaction, interactively with `getpass`. There is still no user creation or role-management API.
- Every endpoint except `GET /api/v1/health`, `GET /api/v1/ready`, `POST /api/v1/auth/register` and `POST /api/v1/auth/login` requires `Authorization: Bearer <access_token>`.
- An inaccessible ticket returns **404**, not **403**, so ticket existence is not disclosed across visibility scopes.
- Role authorization uses the current database user record, so deactivation and role changes take effect on the next request.

## Ticket Lifecycle

Statuses: `open`, `in_progress`, `pending`, `resolved`, `closed`.

```mermaid
stateDiagram-v2
    [*] --> open
    open --> in_progress
    in_progress --> pending
    in_progress --> resolved
    pending --> in_progress
    pending --> resolved
    resolved --> closed
    resolved --> in_progress: reopen
    closed --> [*]
```

Allowed transitions:

| From | To |
| --- | --- |
| `open` | `in_progress` |
| `in_progress` | `pending`, `resolved` |
| `pending` | `in_progress`, `resolved` |
| `resolved` | `closed`, `in_progress` (reopen) |
| `closed` | None (terminal) |

Lifecycle rules:

- Resolving a ticket sets `resolved_at`; closing it sets `closed_at` and keeps `resolved_at`.
- Reopening a resolved ticket (`resolved` → `in_progress`) clears both `resolved_at` and `closed_at`.
- Closed tickets reject every staff status change with **409 Conflict**.
- Customers may edit ticket content only while the ticket is `open`. Once staff move it to any other status, a customer edit returns **409 Conflict**.
- Admins may edit ticket content regardless of status. Agents may not edit ticket content.
- Priority changes are independent of the lifecycle and preserve status, assignment, `resolved_at` and `closed_at`. Staff may change priority on resolved or closed tickets.
- Assignment does not change status, priority, content, `resolved_at` or `closed_at`; only `updated_at` is refreshed. Only active users with the `agent` role can be assigned, and `assigned_agent_id: null` unassigns a ticket.

### Workflow

1. A customer registers and creates a ticket with a title, description and active category.
2. An Admin assigns the ticket to an active Agent.
3. The customer and staff exchange public messages; staff can add internal notes and internal attachments alongside them.
4. The assigned Agent or an Admin moves the ticket through the allowed status transitions.
5. Resolution records `resolved_at`; closing records `closed_at`.
6. Reopening a resolved ticket returns it to `in_progress` and clears both lifecycle timestamps.
7. Audited actions—ticket creation, assignment, status and priority changes, messages, notes and attachment uploads/deletions—record an activity event and, where applicable, a notification in the same transaction.

The `ticket_categories` table is seeded by the Phase 2 migration with `General`, `Technical Support`, `Billing` and `Account Issues`. Tickets can only reference an existing active category.

## Conversations and Internal Notes

ResolveX separates customer-visible communication from staff-only collaboration at the data model, service and route levels.

| Capability | Public messages | Internal notes |
| --- | --- | --- |
| Audience | Customers, assigned Agents and Admins with ticket visibility | Agents and Admins only |
| Endpoint | `/api/v1/tickets/{ticket_id}/messages` | `/api/v1/tickets/{ticket_id}/internal-notes` |
| Closed tickets | Readable; new messages return `409` | Read/write allowed in any status |
| Parent ticket `updated_at` | Refreshed when a message is posted | Never changed |
| Customer visibility | Yes, scoped to their own tickets | Never |
| Attachments | Public ticket attachments | Internal-note attachments |

### Public conversations

- Messages are returned oldest first with `created_at` and ID as a stable tie-breaker.
- A message body is trimmed and must contain 1–5000 characters; unknown fields are rejected with **422**.
- The authenticated user is always recorded as the author. Clients cannot supply an author ID.
- Customers may post on their own tickets, Agents on assigned tickets and Admins on any ticket. Invisible tickets return **404**.
- Closed tickets remain readable but reject new messages with **409**; posting also refreshes the ticket's `updated_at`.
- Message responses contain `id`, `ticket_id`, `body`, `created_at` and a minimal `author` object with `id`, `full_name` and `role`.
- Public attachments can optionally be linked to a public message with the `message_id` form field.

### Internal notes

- Internal notes are staff-only, enforced in both the route dependency and the dedicated service.
- Admins may write on any ticket; Agents only on tickets assigned to them.
- Notes are allowed on tickets in any status, including `resolved` and `closed`, and never change the parent ticket's `updated_at`.
- Customers receive **403**; unassigned tickets and tickets assigned to another Agent return **404**.
- Internal notes are stored separately from public messages and are never included in public message or ticket responses.
- Internal-note attachments are listed and downloaded only through the internal-note attachment endpoints.

## Attachments and Storage Security

Attachments are private by default. Public and internal files use separate storage prefixes, separate database tables and separate API endpoints.

| Aspect | Public attachments | Internal-note attachments |
| --- | --- | --- |
| Visibility | Ticket participants | Staff only |
| Storage prefix | `public/` | `internal/` |
| Linked to | Ticket, optionally a public message | Internal note |
| Upload on a closed ticket | `409 Conflict` | Allowed |
| Delete on a closed ticket | `409 Conflict` | `409 Conflict` |
| Download after closure | Allowed with ticket visibility | Allowed with staff visibility |
| Delete permission | Uploader or Admin | Uploader or Admin |
| API path | `/api/v1/tickets/{ticket_id}/attachments` | `/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments` |

### Storage security

- **Local backend:** files are stored under `ATTACHMENT_STORAGE_DIR` (default `./storage/attachments`), outside `app/` and outside any static web root. The directory is ignored by Git and should be a dedicated private volume in production.
- **Supabase backend:** files are stored in a **private** Supabase Storage bucket through its S3-compatible API. The application never generates public, signed or presigned URLs and never enables public bucket access or browser uploads.
- Supabase S3 credentials are server-side secrets. They are masked in settings output and are never returned in API responses or logs. A storage failure returns a generic `500` (`Attachment storage is unavailable`) without SDK or credential details.
- Object keys are server-generated UUIDs under `public/xx/yy/<uuid>` and `internal/xx/yy/<uuid>`. Storage keys, filesystem paths and checksums are never returned by the API.
- Uploads are written to a temporary private file, validated, then written to private storage (an atomic move for the local backend, or `PutObject` for Supabase). The database stores a SHA-256 checksum for every attachment.
- Deletion removes database metadata first and the stored object after the transaction commits. If physical cleanup fails, the failure is logged and the orphaned object is never referenced or served again.

### Validation and limits

- Maximum size: **10 MiB**, enforced while reading the upload stream.
- Upload routes cap the total multipart request at the attachment limit plus **64 KiB** of overhead; the global JSON/form cap is **1 MiB** by default.
- Zero-byte uploads are rejected with **422**.
- Allowed extensions: `.pdf`, `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.txt`, `.csv`, `.docx`, `.xlsx`.
- Content type is detected from file signatures and Office archive structure; the client `Content-Type` and filename are never trusted for type decisions.
- TXT and CSV uploads must be UTF-8 text without binary control characters.
- Executables, HTML, SVG/XML, archives, macro-enabled Office formats and extension/content mismatches are rejected with **415**.
- Filenames are sanitized against path traversal, control characters, CRLF, bidi characters, invalid display characters and header injection.
- Downloads are served as private, non-cacheable attachments with `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store`, a restrictive content security policy and `Cross-Origin-Resource-Policy: same-origin`.

See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#supabase-storage-deployment) for bucket privacy, credential, backup, migration, quota and smoke-test requirements.

## Activity Timeline and Notifications

### Activity timeline

The ticket activity timeline is an append-only audit trail. It has no create, update or delete endpoints; events are written only by the ticket services.

Activity responses contain `id`, `ticket_id`, `event_type`, `visibility`, `actor`, `details`, `is_backfilled` and `created_at`.

| Event type | Visibility |
| --- | --- |
| `ticket_created` | Public |
| `status_changed` | Public |
| `priority_changed` | Public |
| `assignment_changed` | Internal |
| `public_message_created` | Public |
| `internal_note_created` | Internal |
| `public_attachment_uploaded` | Public |
| `public_attachment_deleted` | Public |
| `internal_attachment_uploaded` | Internal |
| `internal_attachment_deleted` | Internal |

- Metadata stores only allowlisted IDs and enum values. Message bodies, note text, attachment filenames, storage keys, paths, checksums and credentials are never stored in activity records.
- Customers receive only `public` events. Agents and Admins receive all events on visible tickets.
- Customer-visible lifecycle events performed by staff display the actor as `{"id": null, "full_name": "Support team", "role": "<staff role>"}`.
- Internal-note and internal-attachment events, together with assignment history, are filtered at the database-query level before pagination for Customers.
- Events are returned oldest first with `(created_at, id)` as a stable tie-breaker. `skip` defaults to `0`; `limit` defaults to `20` and is capped at `100`.
- Activity is created in the same database transaction as the operation it records; an activity insertion failure rolls the operation back.
- Failed and no-op operations do not create events.
- The activity table is not backfilled. Historical tickets created before the feature was deployed do not have a complete timeline.

### Notifications

Notifications are **in-app only**. They are persisted in the database and retrieved through the REST API; there are no WebSocket, email, push or background-worker deliveries. Clients can poll the unread-count endpoint.

Notification responses contain `id`, `ticket_id`, `ticket_number`, `ticket_title`, `event_type`, a minimal `actor` object (`id`, `full_name`, `role`), `is_read`, `read_at` and `created_at`. Message bodies, internal-note text, attachment filenames, storage keys, checksums and internal activity details are never included. Customer-facing notifications mask staff actors as `{"id": null, "full_name": "Support team", "role": "<role>"}`.

Notifications are generated for:

| Event | Recipients |
| --- | --- |
| `ticket_created` | All active Admins |
| `assignment_changed` | The newly assigned active Agent |
| `public_message_created` | The customer for staff replies; the assigned Agent for customer messages, or active Admins when the ticket is unassigned or the assigned Agent is inactive. Admin replies also notify the assigned Agent. The author is never notified. |
| `status_changed` | The customer, plus the assigned Agent when an Admin performs the change |
| `internal_note_created` | Active Admins and the assigned Agent, excluding the author. Customers never receive internal-note notifications. |
| `public_attachment_uploaded` | The counterpart for standalone attachments. Attachments linked to a public message do not create a second notification. |

Priority changes, ticket content edits, attachment deletions and internal attachments do not create notifications.

Notification behavior:

- Notifications are recipient-scoped. Current ticket visibility is rechecked on every request, so Agents lose access to notifications for tickets they are no longer assigned to.
- Admins cannot access another user's inbox. Customers see only public underlying activity.
- Notification creation is part of the same transaction as the ticket operation and activity record; a notification failure rolls the operation back.
- A unique `(recipient_id, activity_id)` constraint prevents duplicate notifications.
- The notification table is not backfilled. Notification history starts at deployment.
- There is no notification creation, content update, deletion, mark-unread or cross-user inbox endpoint.

## Dashboards and Analytics

All five dashboard endpoints are read-only, require a bearer token and return aggregate data only. They never return ticket descriptions, message bodies, attachment metadata, internal-note text or customer identities. Agent performance exposes only `agent_id`, `full_name` and `is_active`; customer insights expose no customer names, emails or IDs.

| Endpoint | Access | Purpose |
| --- | --- | --- |
| `GET /api/v1/dashboard/overview` | Admins, Agents, Customers | Status counts, workload, total tickets and average resolution time |
| `GET /api/v1/dashboard/trends` | Admins, Agents, Customers | Zero-filled daily or ISO-week created/resolved trend buckets |
| `GET /api/v1/dashboard/distribution` | Admins, Agents, Customers | Current status, priority and category distributions |
| `GET /api/v1/dashboard/agents` | Admins and Agents | Agent workload and performance aggregates |
| `GET /api/v1/dashboard/customers` | Admins only | Customer snapshot, ticket and public-message aggregates |

Key behavior:

- Ticket metrics count tickets whose `created_at` falls in the inclusive UTC date range.
- If `date_from` and `date_to` are omitted, the overview, distribution, agent and customer endpoints use all time. Trends defaults to the last 30 UTC calendar days.
- `date_to` earlier than `date_from` returns **422**; invalid dates return **422**; trend ranges longer than **366 days** return **422**.
- Visibility follows the normal ticket matrix and is applied inside the SQL query before grouping.
- Trends returns zero-filled, ordered points. Weekly buckets use ISO weeks, Monday through Sunday, with partial first and last buckets clipped to the requested range.
- Customer insights are Admin-only and identity-free. Public-message counts use `ticket_messages.created_at`, include Customer and staff messages, and exclude internal notes.

Dashboard limitations:

- Status, priority and category distributions are current snapshots, not values at ticket creation.
- Resolution time is available only for currently resolved or closed tickets. Reopening clears `resolved_at`, so only the latest resolution is measured.
- Agent counts reflect current assignment, not assignment history or resolver identity.
- Activity and notification tables are not backfilled and are not used for historical dashboard KPIs.

## Security

### Authentication and authorization

- Passwords are hashed with **Argon2** through `pwdlib`; password hashes are never returned.
- New access tokens contain `sub`, `iat`, `exp`, `iss`, `aud`, `jti` and `typ`, with the JWT header `typ=JWT`. Defaults are `JWT_ISSUER=resolvex` and `JWT_AUDIENCE=resolvex-api`; `jti` is a unique UUID per token and payload `typ` must be `access`.
- Token verification requires every listed claim, checks the signature and configured algorithm allowlist, verifies issuer and audience, requires payload `typ=access` and a valid UUID `jti`, and preserves expiry, subject and active-user checks. Missing, malformed, partial, tampered or expired tokens receive the existing generic **401** response.
- Role authorization remains driven by the current database user record. Ticket visibility is enforced in the service layer for listing, detail and all staff actions; Agents cannot act on unassigned or another Agent's tickets.
- The JWT release is a hard cutover with no legacy grace period and no token revocation/denylist store. Tokens issued before deployment that lack the new claims are rejected, so all users must log in again after deployment.
- Login performs a dummy Argon2 verification for unknown accounts so unknown-email and wrong-password responses are identical with no early short-circuit. Inactive accounts still return **403** only after valid credentials.

### Rate limiting

Authentication endpoints use fixed-window rate limiting with these defaults:

| Endpoint | Bucket | Limit | Window |
| --- | --- | ---: | ---: |
| `POST /api/v1/auth/login` | Per client IP, all attempts | 20 | 900 seconds |
| `POST /api/v1/auth/login` | Per normalized account, failed attempts | 10 | 900 seconds |
| `POST /api/v1/auth/register` | Per client IP, all attempts | 5 | 3600 seconds |

- Limits and windows are configurable through `LOGIN_RATE_LIMIT_IP_ATTEMPTS`, `LOGIN_RATE_LIMIT_IP_WINDOW_SECONDS`, `LOGIN_RATE_LIMIT_ACCOUNT_ATTEMPTS`, `LOGIN_RATE_LIMIT_ACCOUNT_WINDOW_SECONDS`, `REGISTER_RATE_LIMIT_IP_ATTEMPTS` and `REGISTER_RATE_LIMIT_IP_WINDOW_SECONDS`. All must be positive integers.
- Failed login attempts are counted for both existing and unknown accounts. Account identifiers are normalized and hashed before storage in Redis, so raw email addresses are not used as Redis keys.
- Rate-limited requests return **429** with a generic detail and a positive `Retry-After` header. If the shared Redis backend fails at runtime, staging and production fail closed with a generic **503** response.
- Development and test use a thread-safe in-memory limiter by default. Setting `REDIS_URL` explicitly in development/test enables the Redis backend for local testing.
- Staging and production require `REDIS_URL` and ping Redis during application startup; startup fails if Redis is unavailable. The client is closed during application shutdown. Redis URLs are stored as secrets and are never logged.
- Client IP rate limiting uses the ASGI client address (`request.client.host`) and ignores arbitrary `X-Forwarded-For` headers. Configure Uvicorn trusted proxies explicitly for deployments behind a reverse proxy.

### HTTP and input hardening

- `MAX_REQUEST_BODY_SIZE_BYTES` defaults to **1 MiB** and caps the total JSON or form request body at the ASGI layer. Oversized requests are rejected with **413** before endpoint authentication.
- Attachment upload routes override the global cap to `ATTACHMENT_MAX_SIZE_BYTES + 64 KiB` for multipart boundaries and headers; the attachment service still enforces the 10 MiB file limit.
- Every HTTP response from application middleware includes `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`.
- HSTS is opt-in through `HSTS_MAX_AGE_SECONDS` and must only be enabled for HTTPS-only deployments.
- Validation errors return **422** without the submitted `input` values, so passwords and other user-provided values are not echoed back.
- In `ENVIRONMENT=production`, `/docs`, `/redoc` and `/openapi.json` are disabled.
- Search input is parameterised and LIKE wildcards are escaped; no raw SQL is built from user input.
- Configure a request-body limit at the reverse proxy as well (for example nginx `client_max_body_size`). This provides defense in depth for chunked or unread request bodies.

### Data privacy

- Internal notes are staff-only and enforced in both the route dependency and the dedicated service; they are stored separately from public messages and are never exposed through customer-facing ticket or message responses.
- Activity metadata stores only allowlisted IDs and enum values. Internal activity is filtered for Customers at the query level, and staff actor names are masked as `Support team` in customer-facing activity responses.
- Notifications are recipient-scoped and rechecked against current ticket visibility on every read, unread-count and read-update operation. Admins cannot access another user's inbox. Internal-note and internal-attachment events never create customer notifications, and customer queries additionally require public underlying activity.
- Notification responses expose only ticket identity, event type, masked or permitted actor identity and read state. Message bodies, note text, attachment metadata and internal activity details are never returned.
- Dashboard aggregates apply ticket visibility and date filters inside the SQL query before grouping. Customer insights are Admin-only and identity-free; agent performance exposes only the approved minimal identity fields.
- Passwords, access tokens, Redis credentials, Supabase credentials and raw email addresses are not written to application logs.

### Secrets and operations

- `ENVIRONMENT` is required. Staging and production reject `DEBUG=True`, weak or placeholder secrets, SQLite database URLs, and missing or invalid `REDIS_URL` values at startup.
- Generate a unique `SECRET_KEY` of at least 32 characters for every environment and never commit `.env`. The value is masked in settings representations and is not included in configuration validation errors.
- If `.env` was previously tracked, untrack it (`git rm --cached .env`), rotate the secret and purge it from repository history before sharing the repository.
- If a secret key is exposed, rotate it immediately; all existing access tokens become invalid. Rotating `SECRET_KEY` signs out every user.
- Keep `DEBUG=False` in staging and production.
- Supabase S3 access keys grant full access to all S3 operations across all buckets in the project and bypass RLS policies. Treat them as project-wide server-side secrets, store them only in a secret manager or protected deployment environment, and rotate them through the dashboard followed by a restart.
- CI runs `pip-audit` against the hashed runtime lock and `gitleaks` for secret scanning.

## Database and Migrations

### Database engines

- **SQLite** is the development and test default. The local engine enables WAL journaling, a 5-second busy timeout and foreign-key enforcement. The test suite uses in-memory SQLite unless `TEST_DATABASE_URL` is set.
- **PostgreSQL 17** is required for staging and production and is supported through the `psycopg` driver. The PostgreSQL engine uses a 5-connection pool with 10 overflow connections, a 30-second pool wait, a 1-hour recycle interval, pre-ping and UTC sessions. Each worker can therefore use up to **15** database connections; size PostgreSQL and `WEB_CONCURRENCY` together.

### Schema

| Table | Purpose |
| --- | --- |
| `users` | Accounts with unique email, Argon2 password hash, role and active flag |
| `ticket_categories` | Ticket categories with an active flag; seeded with General, Technical Support, Billing and Account Issues |
| `tickets` | Ticket identity, content, status, priority, customer, optional assignee and lifecycle timestamps |
| `ticket_messages` | Customer-visible public conversation messages |
| `ticket_internal_notes` | Staff-only internal collaboration notes |
| `ticket_attachments` | Public attachment metadata and private storage keys |
| `ticket_internal_note_attachments` | Internal-note attachment metadata and private storage keys |
| `ticket_activities` | Append-only activity timeline with public/internal visibility |
| `ticket_notifications` | Recipient-scoped in-app notifications linked to activity events |

Key constraints and relationships:

- `users.email` is unique and `users.role` is restricted to `customer`, `agent` or `admin`.
- Tickets belong to a customer and category, optionally reference an assigned Agent, and cascade to messages, notes, attachments and activity when deleted.
- Public and internal attachment storage keys are unique and constrained to their `public/` or `internal/` prefix; attachment rows require a positive size and a 64-character SHA-256 checksum.
- Notifications reference an activity event and are protected by a unique `(recipient_id, activity_id)` constraint.

### Migration chain

| Revision | Change |
| --- | --- |
| `0001_create_users` | Users table |
| `0002_ticket_categories_and_tickets` | Ticket categories and tickets |
| `0003_ticket_messages` | Public ticket messages |
| `0004_ticket_internal_notes` | Staff-only internal notes |
| `0005_ticket_attachments` | Public and internal-note attachment tables |
| `0006_ticket_activities` | Append-only activity timeline |
| `0007_ticket_notifications` | Recipient-scoped notifications |
| `0008_portable_constraints_and_role_check` | Portable storage-key constraints and the user role check |

Production is migrated through `0008_portable_constraints_and_role_check`.

Migration commands:

```powershell
alembic current
alembic heads
alembic upgrade head
alembic check
```

`alembic check` should report no new upgrade operations. Exactly one revision must be marked `(head)` before upgrading.

Operational rules:

- Take a database backup before every migration.
- Run migrations as a one-off job before rolling out a new application image. Do not run `alembic upgrade head` from every application replica or from the container start command.
- On hosts without shell access or one-off jobs, run Alembic from a trusted workstation or CI job against the database's external URL.
- Migrations are excluded from Ruff, mypy and Bandit because they are historical, generated schema revisions.

## Testing and CI

The suite currently collects **990 tests**: 983 standard tests plus 7 Redis integration tests that skip when `TEST_REDIS_URL` is unset. Coverage is measured with `pytest-cov` and CI enforces an **80%** minimum.

Test coverage includes authentication, role visibility, ticket creation, editing, assignment, lifecycle transitions, priority updates, search, filters, sorting, pagination, public conversations, internal notes, public and internal attachments, activity timeline, notifications, dashboard aggregates and metrics, invalid input, database constraints, configuration, readiness, security headers, migrations, Admin/Agent provisioning and complete end-to-end workflows.

### Test database behavior

- Without `TEST_DATABASE_URL`, the suite uses in-memory SQLite.
- With `TEST_DATABASE_URL`, the suite runs against a dedicated PostgreSQL database. Tests create and drop their tables, so the target database must be dedicated to the test run.
- The suite sets `ENVIRONMENT=test`, a test-only secret and `DATABASE_URL` from `TEST_DATABASE_URL` before importing the application, so it does not depend on your local `.env`.
- Redis rate-limiter integration tests execute the real Lua script against a server configured by `TEST_REDIS_URL` and skip when it is unset. They use unique `test:rate-limit:*` keys and delete them afterwards.

### GitHub Actions pipeline

CI runs on every push and pull request to `main`, with concurrency cancellation and read-only repository permissions. The workflow has six jobs:

| Job | What it verifies |
| --- | --- |
| **Quality** | Ruff lint, Ruff format check and mypy |
| **Tests** | Full pytest suite against in-memory SQLite with a Redis 7.4 service, coverage measurement, the 80% coverage gate and a coverage artifact upload |
| **Database** (SQLite) | Fresh SQLite database, `alembic upgrade head`, `alembic check` and a single migration head |
| **PostgreSQL** | PostgreSQL 17 service, fresh migration validation, single-head check and the full test suite against PostgreSQL |
| **Docker** | Production image build, excluded-file checks, non-root UID `10001`, attachment-volume writability, migration job, health/readiness smoke tests, production documentation lockdown and non-default `PORT` health checks |
| **Security** | `pip-audit` against the hashed runtime lock and `gitleaks` secret scanning |

The pre-commit configuration runs Ruff and Bandit on every commit, mypy before a push, and pip-audit in the manual stage:

```powershell
pre-commit run mypy --hook-stage pre-push --all-files
pre-commit run pip-audit --hook-stage manual --all-files
```

## Production Deployment

### Current deployment

| Component | Service | Configuration |
| --- | --- | --- |
| API | Render Free | Docker web service bound to Render's injected `PORT`; health check at `/api/v1/health` |
| Database | Neon Free | PostgreSQL 17 through `DATABASE_URL=postgresql+psycopg://...` |
| Redis | Upstash Free | Shared authentication rate-limit state through `REDIS_URL` |
| Attachments | Supabase Free Storage | Private bucket with `ATTACHMENT_STORAGE_BACKEND=supabase` |
| Migrations | Alembic | Production schema at `0008_portable_constraints_and_role_check` |

Live endpoints:

- API: <https://resolvex-api-ui9h.onrender.com>
- Health: <https://resolvex-api-ui9h.onrender.com/api/v1/health>
- Readiness: <https://resolvex-api-ui9h.onrender.com/api/v1/ready>
- Deployment guide: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)

### Production verification

| Check | Result |
| --- | --- |
| Liveness (`/api/v1/health`) | HTTP 200, `{"status":"healthy","service":"ResolveX"}` |
| Readiness (`/api/v1/ready`) | HTTP 200, database `ok` and Redis `ok` |
| Production migrations | Completed through `0008_portable_constraints_and_role_check` |
| Production API smoke tests | Passed |
| Production database smoke tests | Passed |
| Production Redis smoke tests | Passed |
| Attachment upload/download/delete smoke tests | Passed |
| Production documentation | `/docs` and `/openapi.json` return 404 |

### Container image

The production image is based on `python:3.14-slim`, runs as non-root UID/GID `10001`, installs only the hashed `requirements.txt` and serves with configurable Uvicorn workers and trusted proxy headers. The listener defaults to port `8000` for local Docker, but both `CMD` and `HEALTHCHECK` honor `$PORT`, so a host such as Render can inject its own port (`10000` by default).

Build and run it from the repository root:

```sh
docker build --tag resolvex:4.1 .
docker run --detach --name resolvex \
  --publish 8000:8000 \
  --env-file /etc/resolvex/resolvex.env \
  --volume resolvex-attachments:/data/attachments \
  resolvex:4.1
```

Use `/api/v1/health` for liveness and `/api/v1/ready` for readiness. Production disables `/docs`, `/redoc` and `/openapi.json`.

The deployment guide covers required environment variables, one-off migration jobs, local volume permissions, Supabase Storage bucket and credential setup, reverse-proxy and request-size alignment, worker sizing and the approximately 15 database connections per worker, PostgreSQL and attachment backup/restore, rollback guidance and common operational failures.

### Deployment flow

1. Build the image from a reviewed revision that contains `app/`, `migrations/`, `alembic.ini` and the current hashed `requirements.txt`.
2. Provision PostgreSQL 17, Redis and a private Supabase Storage bucket.
3. Set the production environment variables described in [Environment Configuration](#environment-configuration). Keep secrets out of the repository and image.
4. Run Alembic as a one-off migration job from a trusted workstation or CI job against the production database.
5. Deploy the image to Render. Confirm the process binds Render's `PORT` and the health check passes.
6. Verify `/api/v1/health`, `/api/v1/ready`, production documentation lockdown and a disposable attachment upload/download/delete cycle.
7. Configure external PostgreSQL and object-storage backups and monitor provider quotas.

Render runs the same image as a Docker web service bound to its injected `PORT`. Because Render's filesystem is ephemeral, configure `ATTACHMENT_STORAGE_BACKEND=supabase` with a private Supabase Storage bucket rather than a local attachment volume. Use `WEB_CONCURRENCY=1` on the free 512 MB instance and `FORWARDED_ALLOW_IPS=*` on Render only; do not use `*` when the image is directly exposed or behind an untrusted proxy.

The repository's deployment guide also documents Render-hosted PostgreSQL and Key Value as an alternative. The live service uses Neon Free and Upstash Free instead; note that Render Free PostgreSQL expires after 30 days and Render Free Key Value is in-memory. See the [Render deployment section](docs/DEPLOYMENT.md#render-deployment) of the deployment guide for that topology.

<details>
<summary><strong>Free-tier limitations and operational caveats</strong></summary>

| Service | Key limitations |
| --- | --- |
| **Render Free** | 0.1 CPU and 512 MB RAM; services spin down after 15 minutes without traffic and can take about a minute to cold-start; 750 free instance hours per workspace per month; 5 GB outbound bandwidth per month at the time of writing; ephemeral filesystem; no shell, one-off jobs, pre-deploy commands, persistent disks, multiple instances or private-network ingress; services may restart at any time. Render states that free instances are not intended for production applications. |
| **Neon Free** | Free compute, storage and usage quotas apply; databases may scale to zero or be suspended when idle. Verify the current limits and retention terms before storing important data. |
| **Upstash Free** | Monthly command and bandwidth quotas apply. Redis is required for shared rate-limit state in staging and production; if Redis is unavailable, application startup fails and readiness returns 503, while runtime failures fail closed with a generic 503. |
| **Supabase Free Storage** | 1 GB of file storage, 5 GB of egress plus 5 GB of cached egress per month, a 50 MB maximum upload size and at most two active projects; free projects pause after one week of inactivity and do not include managed backups. The application's 10 MiB attachment limit is below the 50 MB upload limit, but storage and egress remain bounded. |

Free tiers are not permanent, unlimited or guaranteed. Quotas, expiration dates, inactivity policies, payment-method requirements and overage terms can change. Verify the current provider terms before handling real user data, and keep external PostgreSQL and object-storage backups because free plans do not provide managed backups.

</details>

## Local Setup

### Prerequisites

- **Python 3.14** — required. The runtime lock is compiled for 3.14; earlier versions are not supported.
- Git.
- Optional: Docker for the production image, PostgreSQL 17 for PostgreSQL parity, and Redis for rate-limiter integration tests.

### Windows PowerShell

```powershell
py -3.14 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Set `ENVIRONMENT=development` in `.env`, then put the generated value in `SECRET_KEY`. Do not commit `.env`.

Run the migrations and start the API:

```powershell
alembic upgrade head
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000/docs> for interactive API documentation. Documentation is served outside production and is disabled when `ENVIRONMENT=production`.

Create the initial administrator:

```powershell
python -m app.create_admin
```

The script prompts for name, email and password. Keep the admin credentials secure.

Provision one Admin and one Agent together in a single transaction after migrations have run:

```powershell
python -m app.provision_accounts
```

The interactive script uses `getpass` and asks for a password confirmation for each account. It creates exactly one `admin` and one `agent` with fixed roles; emails are normalized and validated with the existing `UserCreate` conventions. Re-running with the exact existing Admin/Agent email and role pair is an idempotent no-op. Partial, mismatched or role-swapped existing accounts abort without changes, and unrelated accounts are never modified. Failures roll back explicitly, and the script never creates schema (`Base.metadata.create_all()` is not used) or prints passwords, hashes, database credentials, raw SQL errors or tracebacks. Database target output is sanitized to strip credentials, query strings and fragments. Production, staging and non-local database targets require an interactive TTY and exact confirmation by typing `PROVISION` before any database connection is opened. There is still no user creation or role-management API.

For development tooling:

```powershell
pip install -r requirements-dev.txt
pre-commit install
```

If you already have an older `.env` without `ENVIRONMENT`, add `ENVIRONMENT=development` before starting the application locally. The `ticket_categories` table is seeded by the Phase 2 migration, so a fresh `alembic upgrade head` is enough to create the initial categories.

## Environment Configuration

`.env` is loaded from the project root, independent of the current working directory; real environment variables take precedence. `ENVIRONMENT` is required and accepts `development`, `test`, `staging` or `production`. It has no default, so the application fails at startup if it is missing or invalid.

### Core settings

| Variable | Required | Default | Notes |
| --- | --- | --- | --- |
| `ENVIRONMENT` | Yes | None | `development`, `test`, `staging` or `production` |
| `SECRET_KEY` | Yes | None | At least 32 characters; placeholders are rejected; masked in settings output |
| `APP_NAME` | No | `ResolveX` | Display name |
| `APP_VERSION` | No | `1.0.0` | Display version |
| `DEBUG` | No | `False` | Must be `False` in staging and production |
| `DATABASE_URL` | Staging/production: yes | `sqlite:///./resolvex.db` | Staging and production require an explicit `postgresql+psycopg://` URL |
| `REDIS_URL` | Staging/production: yes | None | `redis://` or `rediss://`; required in staging and production |
| `ALGORITHM` | No | `HS256` | `HS256`, `HS384` or `HS512` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | `30` | Positive integer |
| `JWT_ISSUER` | No | `resolvex` | Keep consistent across all instances |
| `JWT_AUDIENCE` | No | `resolvex-api` | Keep consistent across all instances |
| `MAX_REQUEST_BODY_SIZE_BYTES` | No | `1048576` | 1 MiB JSON/form body cap |
| `HSTS_MAX_AGE_SECONDS` | No | Unset | Only enable for HTTPS-only deployments |
| `ATTACHMENT_STORAGE_BACKEND` | No | `local` | `local` or `supabase` |
| `ATTACHMENT_STORAGE_DIR` | No | `./storage/attachments` | Private path for the local backend |
| `ATTACHMENT_MAX_SIZE_BYTES` | No | `10485760` | Maximum 10 MiB |
| `SUPABASE_STORAGE_BUCKET_NAME` | When backend is `supabase` | None | Private bucket name |
| `SUPABASE_STORAGE_ENDPOINT_URL` | When backend is `supabase` | None | HTTPS S3 endpoint ending in `/storage/v1/s3` |
| `SUPABASE_STORAGE_REGION` | When backend is `supabase` | None | Project region |
| `SUPABASE_STORAGE_ACCESS_KEY_ID` | When backend is `supabase` | None | Server-side S3 access key ID |
| `SUPABASE_STORAGE_SECRET_ACCESS_KEY` | When backend is `supabase` | None | Server-side S3 secret |
| `LOGIN_RATE_LIMIT_IP_ATTEMPTS` | No | `20` | Positive integer |
| `LOGIN_RATE_LIMIT_IP_WINDOW_SECONDS` | No | `900` | Positive integer |
| `LOGIN_RATE_LIMIT_ACCOUNT_ATTEMPTS` | No | `10` | Positive integer |
| `LOGIN_RATE_LIMIT_ACCOUNT_WINDOW_SECONDS` | No | `900` | Positive integer |
| `REGISTER_RATE_LIMIT_IP_ATTEMPTS` | No | `5` | Positive integer |
| `REGISTER_RATE_LIMIT_IP_WINDOW_SECONDS` | No | `3600` | Positive integer |
| `PORT` | No | `8000` in the image | Render injects its own port, `10000` by default |
| `WEB_CONCURRENCY` | No | `2` in the image | Use `1` on Render Free |
| `FORWARDED_ALLOW_IPS` | No | `127.0.0.1` in the image | Trusted proxy IPs/CIDRs; use `*` on Render only |

### Production checklist

- Set `ENVIRONMENT=production` (or `staging`) and `DEBUG=False`.
- Generate a unique `SECRET_KEY` of at least 32 characters and keep it out of source control.
- Set an explicit PostgreSQL `DATABASE_URL`, for example `postgresql+psycopg://resolvex:CHANGE_ME@localhost:5432/resolvex`. SQLite URLs are rejected in staging and production.
- Set an explicit `REDIS_URL` using `redis://` or `rediss://`. Staging and production require Redis for shared authentication rate-limit state, must pass a `PING` at application startup, and reject startup if Redis is unavailable. Keep Redis credentials out of source control and logs.
- Use only `HS256`, `HS384` or `HS512` for `ALGORITHM`, with `ACCESS_TOKEN_EXPIRE_MINUTES` greater than zero.
- Keep `JWT_ISSUER=resolvex` and `JWT_AUDIENCE=resolvex-api` consistent across all instances of the same deployment.
- Rotating `SECRET_KEY` invalidates all existing access tokens, so users must sign in again.
- Existing tokens issued before this release lack the required `iss`, `aud`, `jti` and `typ` claims and are rejected. This is a hard cutover: after deployment every user must log in again to receive a new token.
- Use `/api/v1/health` for liveness and `/api/v1/ready` for readiness in the container or orchestrator.

### Authentication and JWT

New access tokens contain `sub`, `iat`, `exp`, `iss`, `aud`, `jti` and `typ`, with the JWT header `typ=JWT`. Defaults are `JWT_ISSUER=resolvex` and `JWT_AUDIENCE=resolvex-api`; `jti` is a unique UUID per token and payload `typ` must be `access`.

Token verification requires every listed claim, checks the signature and the configured algorithm allowlist, verifies issuer and audience, requires payload `typ=access` and a valid UUID `jti`, and preserves expiry, subject and active-user checks. Missing, malformed, partial, tampered or expired tokens receive the existing generic **401** response. Role authorization remains driven by the current database user record.

This release uses a hard cutover with no legacy grace period and no token revocation/denylist store. Tokens issued before deployment that lack the new claims are rejected, so all users must log in again after deployment.

### Rate limiting and Redis

```dotenv
REDIS_URL=rediss://resolvex:CHANGE_ME@redis.example:6380/0
LOGIN_RATE_LIMIT_IP_ATTEMPTS=20
LOGIN_RATE_LIMIT_IP_WINDOW_SECONDS=900
LOGIN_RATE_LIMIT_ACCOUNT_ATTEMPTS=10
LOGIN_RATE_LIMIT_ACCOUNT_WINDOW_SECONDS=900
REGISTER_RATE_LIMIT_IP_ATTEMPTS=5
REGISTER_RATE_LIMIT_IP_WINDOW_SECONDS=3600
```

When the API runs behind a reverse proxy, configure Uvicorn's trusted-proxy support so it rewrites the ASGI client address only for known proxies:

```powershell
uvicorn app.main:app --proxy-headers --forwarded-allow-ips="10.0.0.10"
```

Replace the example with the actual reverse-proxy address or network. Do not use `--forwarded-allow-ips="*"` on an internet-facing service that is directly reachable.

### Attachments and Supabase Storage

```dotenv
# local (default) or supabase. The supabase backend requires the
# SUPABASE_STORAGE_* settings from .env.example.
ATTACHMENT_STORAGE_BACKEND=local
# Private path for the local backend, outside app/ and any static mount.
ATTACHMENT_STORAGE_DIR=./storage/attachments
# Maximum upload size; the hard upper bound is 10 MiB (10485760 bytes).
ATTACHMENT_MAX_SIZE_BYTES=10485760
```

The local storage directory is ignored by Git. Keep it outside any web server static root. For production, use a dedicated private volume (local backend) or a private Supabase Storage bucket (`ATTACHMENT_STORAGE_BACKEND=supabase` with `SUPABASE_STORAGE_BUCKET_NAME`, `SUPABASE_STORAGE_ENDPOINT_URL`, `SUPABASE_STORAGE_REGION`, `SUPABASE_STORAGE_ACCESS_KEY_ID` and `SUPABASE_STORAGE_SECRET_ACCESS_KEY`). The Supabase backend is required on hosts with an ephemeral filesystem such as Render Free.

### HTTP request limits and security headers

- `MAX_REQUEST_BODY_SIZE_BYTES` defaults to **1 MiB** and caps the total JSON or form request body at the ASGI layer. The application rejects oversized requests with **413** before endpoint authentication.
- Both attachment upload routes override the global cap to `ATTACHMENT_MAX_SIZE_BYTES + 64 KiB` to allow for multipart boundaries and headers. The attachment service still enforces the 10 MiB file limit and returns its existing 413 response for a file that is one byte over the limit.
- A request with a known `Content-Length` above the cap is rejected before the body is read. Chunked requests without `Content-Length` are counted while the endpoint reads the body and are rejected once the cumulative size exceeds the cap. An endpoint that does not read a request body cannot apply the application-level check, so a reverse-proxy body limit is still recommended.
- Every HTTP response from application middleware includes `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and `Referrer-Policy: no-referrer`. Attachment downloads keep their additional `Content-Security-Policy`, `Cache-Control: private, no-store` and `Cross-Origin-Resource-Policy: same-origin` headers.
- Set `HSTS_MAX_AGE_SECONDS` only when the API is served exclusively over HTTPS; it is disabled by default. Example for one year: `HSTS_MAX_AGE_SECONDS=31536000`.
- Validation errors return **422** without the submitted `input` values, so passwords and other user-provided values are not echoed back.
- In `ENVIRONMENT=production`, `/docs`, `/redoc` and `/openapi.json` are disabled. They remain available in development, test and staging.
- Configure a request-body limit at the reverse proxy as well (for example nginx `client_max_body_size`, Caddy request-body limits, or the equivalent). This provides defense in depth for chunked or unread request bodies.

```dotenv
MAX_REQUEST_BODY_SIZE_BYTES=1048576
# HSTS_MAX_AGE_SECONDS=31536000
```

### Database connection

SQLite remains the default for development and test. PostgreSQL 17 is required for staging and production and is supported through the `psycopg` driver included in the runtime lock:

```dotenv
DATABASE_URL=postgresql+psycopg://resolvex:CHANGE_ME@localhost:5432/resolvex
```

The PostgreSQL engine uses a 5-connection pool with 10 overflow connections, a 30-second pool wait, a 1-hour recycle interval, pre-ping and UTC sessions. Each worker can therefore use up to 15 database connections; size PostgreSQL and `WEB_CONCURRENCY` together as described in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). The SQLite engine enables WAL journaling, a 5-second busy timeout and foreign-key enforcement.

To run the test suite against PostgreSQL, point `TEST_DATABASE_URL` at a disposable database:

```powershell
$env:TEST_DATABASE_URL="postgresql+psycopg://resolvex:CHANGE_ME@localhost:5432/resolvex_test"
pytest -q
```

Tests create and drop their tables, so the target database must be dedicated to the test run. Without `TEST_DATABASE_URL`, the suite uses in-memory SQLite.

## Test and Code-Quality Commands

Install the development lock first:

```powershell
pip install -r requirements-dev.txt
pre-commit install
```

### Tests

```powershell
pytest -q
```

Run the Redis rate-limiter integration tests against a disposable Redis database:

```powershell
$env:TEST_REDIS_URL = "redis://localhost:6379/0"
pytest tests/test_rate_limit_redis.py -q
```

Run the suite with coverage:

```powershell
pytest --cov=app --cov-report=term-missing
```

`pytest-cov` is included in the development lock. CI enforces `--cov-fail-under=80` and uploads `coverage.xml` as an artifact.

### Code quality and security

```powershell
ruff check .
ruff format --check .
mypy app
bandit -c pyproject.toml -q -r app
pip-audit --strict --require-hashes -r requirements.txt
pre-commit run --all-files
```

The pre-commit configuration runs Ruff and Bandit on every commit, mypy before a push, and pip-audit in the manual stage:

```powershell
pre-commit run mypy --hook-stage pre-push --all-files
pre-commit run pip-audit --hook-stage manual --all-files
```

Migrations are excluded from Ruff, mypy and Bandit because they are historical, generated schema revisions.

### Migration checks

```powershell
alembic current
alembic check
```

`alembic check` should report no new upgrade operations.

### Dependency locks

Runtime dependencies are pinned in `requirements.txt`. Development and test dependencies are pinned in `requirements-dev.txt`, which also includes the runtime lock. `requirements.in` and `requirements-dev.in` are the source dependency lists. Regenerate both hashed, cross-platform locks with uv 0.13.15:

```powershell
uv pip compile requirements.in --universal --generate-hashes --python-version 3.14 --output-file requirements.txt
uv pip compile requirements-dev.in --universal --generate-hashes --python-version 3.14 --output-file requirements-dev.txt
```

## Project Structure

```text
ResolveX/
├── app/
│   ├── api/
│   │   ├── deps.py                 # Authentication, role and database dependencies
│   │   └── v1/
│   │       ├── router.py           # API router composition
│   │       └── endpoints/          # auth, users, tickets, notifications, dashboard
│   ├── core/
│   │   ├── config.py               # Pydantic settings and environment validation
│   │   ├── security.py             # JWT creation/verification and Argon2
│   │   ├── rate_limit.py           # In-memory and Redis fixed-window limiting
│   │   └── http_security.py        # Baseline security headers
│   ├── db/
│   │   ├── base.py                 # SQLAlchemy declarative base
│   │   └── session.py              # Engine, pooling and SQLite pragmas
│   ├── models/                     # Users, tickets, messages, notes, attachments, activity, notifications
│   ├── schemas/                    # Pydantic request/response schemas
│   ├── services/                   # Business logic, visibility and transactional workflows
│   │   └── provisioning.py         # Atomic fixed-role Admin and Agent provisioning
│   ├── main.py                     # FastAPI application, health and readiness
│   ├── create_admin.py             # Initial administrator bootstrap
│   └── provision_accounts.py       # Interactive Admin and Agent provisioning CLI
├── migrations/
│   └── versions/                   # Alembic revisions 0001-0008
├── tests/                          # Pytest suite
├── docs/
│   └── DEPLOYMENT.md               # Production deployment and operations guide
├── .github/
│   └── workflows/
│       └── ci.yml                  # Six-job GitHub Actions pipeline
├── Dockerfile                      # Non-root production image
├── alembic.ini
├── pyproject.toml                  # Ruff, mypy, Bandit and pytest configuration
├── requirements.in
├── requirements.txt                # Hashed runtime lock
├── requirements-dev.in
├── requirements-dev.txt            # Hashed development and test lock
├── .env.example
└── README.md
```

## API Reference

The API is served under `/api/v1`. Production base URL: <https://resolvex-api-ui9h.onrender.com/api/v1>. Local base URL: `http://127.0.0.1:8000/api/v1`.

<details>
<summary><strong>Open the full endpoint reference</strong></summary>

### Conventions

- All timestamps are UTC.
- All endpoints except `GET /api/v1/health`, `GET /api/v1/ready`, `POST /api/v1/auth/register` and `POST /api/v1/auth/login` require `Authorization: Bearer <access_token>`.
- Pagination uses `skip` (default `0`, minimum `0`) and `limit` (default `20`, minimum `1`, maximum `100`).
- User responses contain `id`, `full_name`, `email`, `role`, `is_active`, `created_at` and `updated_at`. Password hashes are never returned.
- Ticket responses contain `id`, `ticket_number`, `title`, `description`, `status`, `priority`, `category_id`, `customer_id`, `assigned_agent_id`, `created_at`, `updated_at`, `resolved_at` and `closed_at`. Customer/agent details and credentials are not embedded in ticket responses.
- An inaccessible ticket returns **404**, not **403**, so ticket existence is not disclosed across visibility scopes.

### Endpoint index

| Method | Path | Access |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Public |
| `GET` | `/api/v1/ready` | Public |
| `POST` | `/api/v1/auth/register` | Public |
| `POST` | `/api/v1/auth/login` | Public |
| `GET` | `/api/v1/auth/me` | Authenticated |
| `GET` | `/api/v1/users` | Admin |
| `GET` | `/api/v1/users/{user_id}` | Admin |
| `POST` | `/api/v1/tickets` | Customer |
| `GET` | `/api/v1/tickets` | Authenticated, role-scoped |
| `GET` | `/api/v1/tickets/assigned` | Agent |
| `GET` | `/api/v1/tickets/{ticket_id}` | Authenticated, role-scoped |
| `PATCH` | `/api/v1/tickets/{ticket_id}` | Customer, Admin |
| `PATCH` | `/api/v1/tickets/{ticket_id}/assign` | Admin |
| `PATCH` | `/api/v1/tickets/{ticket_id}/status` | Admin, Agent |
| `PATCH` | `/api/v1/tickets/{ticket_id}/priority` | Admin, Agent |
| `POST` | `/api/v1/tickets/{ticket_id}/messages` | Authenticated, role-scoped |
| `GET` | `/api/v1/tickets/{ticket_id}/messages` | Authenticated, role-scoped |
| `POST` | `/api/v1/tickets/{ticket_id}/internal-notes` | Staff |
| `GET` | `/api/v1/tickets/{ticket_id}/internal-notes` | Staff |
| `GET` | `/api/v1/tickets/{ticket_id}/activity` | Authenticated, role-scoped |
| `GET` | `/api/v1/notifications` | Authenticated |
| `GET` | `/api/v1/notifications/unread-count` | Authenticated |
| `PATCH` | `/api/v1/notifications/{notification_id}/read` | Authenticated |
| `PATCH` | `/api/v1/notifications/read-all` | Authenticated |
| `GET` | `/api/v1/dashboard/overview` | Authenticated, role-scoped |
| `GET` | `/api/v1/dashboard/trends` | Authenticated, role-scoped |
| `GET` | `/api/v1/dashboard/distribution` | Authenticated, role-scoped |
| `GET` | `/api/v1/dashboard/agents` | Staff |
| `GET` | `/api/v1/dashboard/customers` | Admin |
| `POST` | `/api/v1/tickets/{ticket_id}/attachments` | Authenticated, role-scoped |
| `GET` | `/api/v1/tickets/{ticket_id}/attachments` | Authenticated, role-scoped |
| `GET` | `/api/v1/tickets/{ticket_id}/attachments/{attachment_id}/download` | Authenticated, role-scoped |
| `DELETE` | `/api/v1/tickets/{ticket_id}/attachments/{attachment_id}` | Uploader or Admin |
| `POST` | `/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments` | Staff |
| `GET` | `/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments` | Staff |
| `GET` | `/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}/download` | Staff |
| `DELETE` | `/api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}` | Uploader or Admin |

### Health

- `GET /api/v1/health` — public liveness; returns `{"status": "healthy", ...}` without touching PostgreSQL or Redis.
- `GET /api/v1/ready` — public readiness; checks database connectivity and Redis availability. Returns **200** when both are healthy and **503** otherwise. The response contains only fixed status values and never exposes exception details or secrets.

### Authentication

- `POST /api/v1/auth/register` — public.
  - Body: `full_name` (2–120 chars), `email`, `password` (8–128 chars).
  - Creates a Customer only. Returns **201** with the user.
  - **409** if the email already exists; **422** for invalid input.
- `POST /api/v1/auth/login` — public OAuth2 password form (`username` = email, `password` = password).
  - **200**: `{"access_token": "...", "token_type": "bearer"}`.
  - **401** for invalid credentials; **403** for an inactive account; **429** with `Retry-After` when rate-limited; **503** if Redis-backed rate limiting is unavailable.
- `GET /api/v1/auth/me` — authenticated.
  - **200** with the current user; **401** for a missing, invalid, expired, malformed or inactive-user token.

### Users (Admin only)

- `GET /api/v1/users` — **200** with all users.
- `GET /api/v1/users/{user_id}` — **200** with one user; **404** if missing.
- Non-admins receive **403**.

### Tickets

- `POST /api/v1/tickets` — **Customer only**.
  - Body: `title` (1–200 chars), `description` (non-empty), `category_id`.
  - Server-owned fields (`customer_id`, `status`, `priority`, `ticket_number`, timestamps, `assigned_agent_id`) are rejected with **422**.
  - **201** with the ticket. **404** if the category does not exist; **422** if the category is inactive.
- `GET /api/v1/tickets` — authenticated; visibility is role-scoped: Customers see their own tickets, Agents see tickets assigned to them, Admins see all tickets.
  - Query parameters:
    - `search` — case-insensitive substring match on ticket number, title or description. `%` and `_` are treated literally; blank search is ignored.
    - `status` — `open`, `in_progress`, `pending`, `resolved` or `closed`.
    - `priority` — `low`, `medium`, `high` or `urgent`.
    - `category_id` — positive category ID.
    - `assigned_agent_id` — Agent ID; `0` selects unassigned tickets.
    - `customer_id` — positive customer ID.
    - `date_from`, `date_to` — inclusive UTC dates matched against `created_at`; `date_to` must not be earlier than `date_from`.
    - `sort_by` — `created_at` (default), `updated_at` or `priority`.
    - `sort_order` — `asc` or `desc` (default `desc`).
    - `skip` — default `0`, minimum `0`.
    - `limit` — default `20`, minimum `1`, maximum `100`.
  - Filters combine with AND logic and never override role visibility. Customers may only pass their own `customer_id`; Agents may only pass their own non-zero `assigned_agent_id`. A cross-scope identity filter returns **403**. Other non-identity filters are safely intersected with visibility.
  - Default ordering is newest first. Sorting ties are broken by ticket ID for deterministic pagination.
  - Returns **200** with a list (possibly empty); **422** for invalid query values.
- `GET /api/v1/tickets/assigned?skip=0&limit=20` — **Agent only**.
  - Returns **200** with the Agent's assigned tickets, newest first.
  - **403** for Customers/Admins; **422** for invalid pagination.
- `GET /api/v1/tickets/{ticket_id}` — authenticated.
  - **200** with the ticket if it is visible to the caller.
  - **404** if the ticket does not exist or is outside the caller's visibility.
  - **422** if `ticket_id` is not an integer.
- `PATCH /api/v1/tickets/{ticket_id}` — Customers and Admins only.
  - Body: at least one of `title`, `description`, `category_id`; explicit `null` and unknown fields are rejected with **422**.
  - Customers may edit only their own `open` tickets. Admins may edit any ticket, including resolved and closed tickets. Agents receive **403**.
  - **200** with the updated ticket; **404** if missing/not visible or the new category does not exist; **409** when a customer edits a non-open ticket; **422** for invalid input or an inactive category.
- `PATCH /api/v1/tickets/{ticket_id}/assign` — **Admin only**.
  - Body: `assigned_agent_id` — positive user ID, or `null` to unassign.
  - The target user must exist, have the `agent` role and be active.
  - **200** with the ticket. **404** if the ticket or target user is missing; **422** if the target is not an active Agent or the payload is malformed.
  - Reassignment replaces the current assignee. Assignment does not alter status, priority, content, `resolved_at` or `closed_at`; only `updated_at` is refreshed.
- `PATCH /api/v1/tickets/{ticket_id}/status` — Admins and Agents.
  - Body: `status` — one of the five documented statuses.
  - Admins may act on any ticket; Agents only on tickets assigned to them.
  - Only transitions in the lifecycle table above are accepted.
  - **200** with the ticket; **403** for Customers; **404** if missing or not visible to the Agent; **409** for an invalid/terminal transition; **422** for a malformed status value.
- `PATCH /api/v1/tickets/{ticket_id}/priority` — Admins and Agents.
  - Body: `priority` — `low`, `medium`, `high` or `urgent`.
  - Admins may act on any ticket; Agents only on tickets assigned to them.
  - **200** with the ticket; **403** for Customers; **404** if missing or not visible to the Agent; **422** for a malformed priority value.
  - Priority changes preserve status, assignment and lifecycle timestamps, including on closed tickets.

### Public conversations

- `POST /api/v1/tickets/{ticket_id}/messages` — authenticated.
  - Body: `body` (trimmed, 1–5000 characters); unknown fields are rejected with **422**.
  - The authenticated user is always recorded as the author.
  - Customers may post on their own tickets, Agents on assigned tickets and Admins on any ticket. Invisible tickets return **404**.
  - Closed tickets return **409**; posting also refreshes the ticket's `updated_at`.
  - **201** with the message.
- `GET /api/v1/tickets/{ticket_id}/messages?skip=0&limit=20` — authenticated.
  - Uses the same ticket visibility rules as ticket detail.
  - Returns messages oldest first, with `created_at` and ID as a stable tie-breaker.
  - Response messages contain `id`, `ticket_id`, `body`, `created_at` and a minimal `author` object with `id`, `full_name` and `role`.
  - **200** with a list (possibly empty); **404** for missing/invisible tickets; **422** for invalid pagination.

### Internal notes

- `POST /api/v1/tickets/{ticket_id}/internal-notes` — Admins and Agents only.
  - Body: `body` (trimmed, 1–5000 characters); unknown or server-owned fields are rejected with **422**.
  - Admins may write on any ticket; Agents only on tickets assigned to them.
  - Notes are allowed on tickets in any status, including `resolved` and `closed`, and never change the parent ticket's `updated_at`.
  - Customers receive **403**; unassigned tickets and tickets assigned to another Agent return **404**.
  - **201** with the note.
- `GET /api/v1/tickets/{ticket_id}/internal-notes?skip=0&limit=20` — Admins and Agents only.
  - Uses the same staff visibility rules as note creation.
  - Returns notes oldest first, with `created_at` and ID as a stable tie-breaker.
  - Response notes contain `id`, `ticket_id`, `body`, `created_at` and a minimal `author` object with `id`, `full_name` and `role`.
  - **200** with a list (possibly empty); **403** for Customers; **404** for missing or invisible tickets; **422** for invalid pagination.
  - Internal notes are never included in public message or ticket responses.

### Activity timeline

- `GET /api/v1/tickets/{ticket_id}/activity?skip=0&limit=20` — authenticated.
  - Uses the same ticket visibility rules as ticket detail: Customers see their own tickets, Agents see assigned tickets and Admins see any ticket.
  - Inaccessible or missing tickets return **404**; activity is read-only and has no create, update or delete endpoints.
  - Returns events oldest first using `(created_at, id)` as a stable tie-breaker. `skip` defaults to `0`; `limit` defaults to `20` and is capped at `100`.
  - Customers receive only `public` events. Agents and Admins receive all events on visible tickets.
  - Customer-visible lifecycle events performed by staff display the actor as `{"id": null, "full_name": "Support team", "role": "<staff role>"}`.
  - Internal-note and internal-attachment events, together with assignment history, are `internal` and are filtered at the database-query level before pagination for Customers.
  - **200** with a list (possibly empty); **401** for unauthenticated or inactive users; **404** for missing/invisible tickets; **422** for invalid pagination.

Activity event types are `ticket_created`, `status_changed`, `priority_changed`, `assignment_changed`, `public_message_created`, `internal_note_created`, `public_attachment_uploaded`, `public_attachment_deleted`, `internal_attachment_uploaded` and `internal_attachment_deleted`. Ticket content edits are not recorded as activity events. Failed and no-op operations do not create events. Activity is created in the same database transaction as the operation it records; activity insertion failure rolls the operation back. The activity table is not backfilled, so historical tickets do not have a complete timeline.

### Notifications

Notifications are **in-app only**. They are persisted in the database and retrieved through the REST API; there are no WebSocket, email, push or background-worker deliveries. Clients can poll the unread-count endpoint.

Notification responses contain `id`, `ticket_id`, `ticket_number`, `ticket_title`, `event_type`, a minimal `actor` object (`id`, `full_name`, `role`), `is_read`, `read_at` and `created_at`. Message bodies, internal-note text, attachment filenames, storage keys, checksums and internal activity details are never included. Customer-facing notifications mask staff actors as `{"id": null, "full_name": "Support team", "role": "<role>"}`.

- `GET /api/v1/notifications` — authenticated.
  - Returns only the caller's own visible notifications, newest first using `(activity.created_at, activity.id)` as a stable tie-breaker.
  - Query parameters:
    - `is_read` — `true` or `false`.
    - `ticket_id` — positive ticket ID.
    - `event_type` — `ticket_created`, `assignment_changed`, `public_message_created`, `status_changed`, `internal_note_created` or `public_attachment_uploaded`.
    - `skip` — default `0`, minimum `0`.
    - `limit` — default `20`, minimum `1`, maximum `100`.
  - Current ticket visibility is rechecked on every request. Agents lose access to notifications for tickets they are no longer assigned to. Customers see only public underlying activity.
  - **200** with a list (possibly empty); **401** for unauthenticated or inactive users; **422** for invalid query values.
- `GET /api/v1/notifications/unread-count` — authenticated.
  - Returns `{"unread_count": N}` for the caller's currently visible unread notifications.
- `PATCH /api/v1/notifications/{notification_id}/read` — authenticated.
  - Marks one visible notification read. Repeating the request is idempotent and preserves the original `read_at`.
  - **200** with the notification; **404** if the notification does not exist, belongs to another user, or is no longer visible.
- `PATCH /api/v1/notifications/read-all` — authenticated.
  - Marks all currently visible unread notifications for the caller as read.
  - **200** with `{"updated": N}`.

Notification creation is part of the same database transaction as the ticket operation and activity record. A notification failure rolls the operation back. Notification rows are protected by a unique `(recipient_id, activity_id)` constraint. The notification table is not backfilled, so notification history starts at deployment. There is no notification creation, content update, deletion, mark-unread or cross-user inbox endpoint.

### Dashboard

All dashboard endpoints are read-only, require a valid bearer token and return aggregate data only. They never return ticket descriptions, message bodies, attachment metadata, internal-note text or customer identities. Agent performance exposes only `agent_id`, `full_name` and `is_active`; customer insights expose no customer names, emails or IDs.

Ticket metrics count tickets whose `created_at` falls in the inclusive UTC date range. If `date_from` and `date_to` are omitted, the overview, distribution, agent and customer endpoints use all time. `date_to` earlier than `date_from` returns **422**. Invalid dates return **422**.

- `GET /api/v1/dashboard/overview` — Admins, Agents and Customers.
  - Optional `date_from`, `date_to`.
  - Returns `period`, current status counts, total tickets, `unassigned_tickets`, `unassigned_active_tickets`, `average_resolution_seconds` and `resolved_tickets_measured`.
  - `unassigned_active_tickets` counts only `open`, `in_progress` and `pending`.
  - `average_resolution_seconds` uses `resolved_at - created_at` for measurable resolved/closed tickets, ignores negative durations and is `null` when no ticket is measurable.
  - Visibility follows the normal ticket matrix: Customers see their own tickets, Agents see assigned tickets and Admins see all tickets.
- `GET /api/v1/dashboard/trends` — Admins, Agents and Customers.
  - Optional `date_from`, `date_to`; `interval` is `day` (default) or `week`.
  - Defaults to the last 30 UTC calendar days. If only `date_to` is supplied, `date_from` is 29 days earlier; if only `date_from` is supplied, `date_to` is today in UTC.
  - Returns zero-filled, ordered `points` with `period_start`, `period_end`, `tickets_created` and `tickets_resolved`.
  - `tickets_created` is counted by `created_at`; `tickets_resolved` is counted by the current `resolved_at`, so a ticket created earlier may appear in a later resolution bucket.
  - Weekly buckets use ISO weeks, Monday through Sunday, with partial first and last buckets clipped to the requested range.
  - Ranges longer than **366 days** return **422**.
- `GET /api/v1/dashboard/distribution` — Admins, Agents and Customers.
  - Optional `date_from`, `date_to`.
  - Returns current status, priority and category distributions for the period's ticket cohort.
  - Every status and priority value is returned, and every category is returned, including zero-count rows, with deterministic ordering.
  - Visibility is applied before grouping.
- `GET /api/v1/dashboard/agents` — Admins and Agents.
  - Optional `date_from`, `date_to`, `agent_id`, `skip` and `limit`.
  - Admins see all agents, including inactive and zero-ticket agents; Agents see only their own row. An Agent requesting another `agent_id` receives **403**.
  - `skip` defaults to `0`; `limit` defaults to `20` and is capped at `100`.
  - Counts are for tickets created in the period that are currently assigned to the Agent. `resolved_tickets` means the assigned ticket has `resolved_at` set; it is not proof that the Agent performed the resolution.
  - `active_assigned_tickets` covers `open`, `in_progress` and `pending`.
  - Default ordering is `assigned_tickets` descending, then `agent_id` ascending.
- `GET /api/v1/dashboard/customers` — **Admin only**; Agents and Customers receive **403**.
  - Optional `date_from`, `date_to`.
  - Returns customer snapshot counts, new customers by `users.created_at`, ticket and repeat-customer counts for the period, customers with active period tickets, average tickets per customer and public-message counts split by author role.
  - `total_customers` includes inactive customers; `active_customers` is the active snapshot.
  - `repeat_customers` means at least two period tickets, not all-time returning customers. `average_tickets_per_customer` is `null` when no customer has a period ticket.
  - Public-message counts use `ticket_messages.created_at` in the period, include Customer and staff messages, and exclude internal notes.
  - No customer names, emails, IDs, ticket content, message bodies or internal notes are returned.

Dashboard data limitations:

- Status, priority and category distributions are current snapshots, not the values at ticket creation.
- Resolution time is available only for currently resolved/closed tickets. Reopening clears `resolved_at`, so only the latest resolution is measured.
- Agent counts reflect current assignment, not assignment history or resolver identity.
- Activity and notification tables are not backfilled and are not used for historical dashboard KPIs.

### Public ticket attachments

Public attachment responses contain `id`, `ticket_id`, `message_id`, `original_filename`, `content_type`, `size_bytes`, `created_at` and a minimal `uploaded_by` object (`id`, `full_name`, `role`). Storage keys and filesystem paths are never returned.

- `POST /api/v1/tickets/{ticket_id}/attachments` — authenticated.
  - `multipart/form-data` field `file`; optional form field `message_id` to link the attachment to a public message on the same ticket.
  - Uses normal ticket visibility: Customers on their own tickets, Agents on assigned tickets, Admins on any ticket.
  - Public uploads are rejected with **409** on closed tickets and refresh the ticket's `updated_at`.
  - **201** with metadata.
- `GET /api/v1/tickets/{ticket_id}/attachments?skip=0&limit=20` — authenticated.
  - Lists public attachments oldest first. Optional `message_id` filters to one public message.
  - **200** with a list; **404** for missing/invisible tickets; **422** for invalid pagination.
- `GET /api/v1/tickets/{ticket_id}/attachments/{attachment_id}/download` — authenticated.
  - **200** streams the file as `Content-Disposition: attachment` with `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store` and a restrictive content security policy.
  - **404** for a missing attachment, an attachment linked to another ticket, or an inaccessible ticket. Downloads remain available after a ticket is closed.
- `DELETE /api/v1/tickets/{ticket_id}/attachments/{attachment_id}` — uploader or Admin.
  - **204** on success; **403** for a different non-admin uploader; **409** on a closed ticket; **404** for a missing/mismatched attachment or ticket.

### Internal-note attachments

Internal-note attachment responses contain `id`, `internal_note_id`, `original_filename`, `content_type`, `size_bytes`, `created_at` and a minimal `uploaded_by` object. They are stored separately from public attachments and are never listed or downloaded through public attachment endpoints.

- `POST /api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments` — Admins and Agents only.
  - `multipart/form-data` field `file`.
  - Admins may upload on any ticket; Agents only on assigned tickets. The note must belong to the ticket.
  - Internal uploads are allowed on closed tickets and never change the parent ticket's `updated_at`.
  - **201** with metadata; **403** for Customers; **404** for invisible tickets, mismatched notes, or unassigned Agents.
- `GET /api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments` — Admins and Agents only.
  - **200** with a list; **403** for Customers; **404** for invisible tickets or mismatched notes.
- `GET /api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}/download` — Admins and Agents only.
  - Uses the same private download headers as public attachments.
  - **403** for Customers; **404** for invisible tickets or mismatched notes.
- `DELETE /api/v1/tickets/{ticket_id}/internal-notes/{note_id}/attachments/{attachment_id}` — uploader or Admin.
  - **204** on success; **403** for other staff; **409** on a closed ticket; **404** for invisible tickets or mismatched notes.

### Attachment validation and limits

- Maximum size: **10 MiB**, enforced while reading the upload stream.
- Upload routes cap the total multipart request at the attachment limit plus 64 KiB of overhead; the global JSON/form cap is 1 MiB by default.
- Zero-byte uploads are rejected.
- Allowed extensions: `.pdf`, `.png`, `.jpg`, `.jpeg`, `.gif`, `.webp`, `.txt`, `.csv`, `.docx`, `.xlsx`.
- Content type is detected from file signatures and Office archive structure; the client `Content-Type` and filename are never trusted for type decisions.
- TXT and CSV uploads must be UTF-8 text without binary control characters.
- Executables, HTML, SVG/XML, archives, macro-enabled Office formats and extension/content mismatches are rejected with **415**.
- Uploads are written to a temporary file, validated, then written to private storage under `public/` or `internal/`. Files are stored by server-generated UUID keys and hashed with SHA-256.
- Filenames are sanitized against path traversal, control characters, CRLF, bidi characters, invalid display characters and header injection.
- Deletion removes database metadata first and the stored file after the transaction commits. If physical cleanup fails, the failure is logged and the orphaned file is never referenced or served again.

### Error status codes

- **401 Unauthorized** — missing, malformed, invalid, expired or inactive-user token.
- **403 Forbidden** — authenticated but the role or filter scope is not allowed, a Customer attempts to access internal notes, an Agent requests another Agent's dashboard row, or a non-admin requests customer insights.
- **404 Not Found** — missing resource, a ticket outside the caller's visibility scope, an internal note requested by an unassigned Agent, or a notification that is missing, owned by another user, or no longer visible.
- **409 Conflict** — invalid ticket status transition, a customer editing a ticket that is no longer open, posting a message to a closed ticket, uploading/deleting a public attachment on a closed ticket, or deleting an internal-note attachment on a closed ticket.
- **413 Content Too Large** — the request body exceeds the global limit, or an attachment exceeds the configured maximum size.
- **415 Unsupported Media Type** — unsupported, mismatched or unsafe attachment content.
- **422 Unprocessable Content** — schema validation failure, invalid enum value, inactive category, invalid assignment target, invalid dashboard date range or a trend range longer than 366 days, or an empty attachment.

</details>

## Roadmap

| Status | Item |
| --- | --- |
| Complete | Backend phases I–V: foundation and authentication, ticket management and lifecycle, conversations/internal notes/attachments/activity/notifications, dashboards, and production hardening/deployment |
| Complete | Live production deployment on Render Free with Neon Free, Upstash Free Redis and Supabase Free Storage |
| Complete | Six-job GitHub Actions CI pipeline with an 80% coverage gate |
| Planned | Frontend application; not implemented in this repository |
| Not implemented | User creation and role-management API; Admin and Agent accounts are provisioned through `python -m app.provision_accounts` |
| Not implemented | Email, push or WebSocket notification delivery; notifications are in-app only |
| Not implemented | Background workers, exports and a caching layer |

Planned and unimplemented items are listed explicitly so the current scope of the repository stays clear.

## Documentation

- [Production deployment guide](docs/DEPLOYMENT.md) — Docker image layout, Render deployment, Supabase Storage, environment configuration, migrations, health checks, backups, restore, rollback and common operational failures.
- [CI workflow](.github/workflows/ci.yml) — six-job quality, test, database, PostgreSQL, Docker and security pipeline.
- [Environment template](.env.example) — documented runtime settings and defaults.
- [Alembic configuration](alembic.ini) — migration environment.
- [Project configuration](pyproject.toml) — Ruff, mypy, Bandit and pytest settings.
- [Dockerfile](Dockerfile) — non-root production image.
- [Live API](https://resolvex-api-ui9h.onrender.com), [health](https://resolvex-api-ui9h.onrender.com/api/v1/health) and [readiness](https://resolvex-api-ui9h.onrender.com/api/v1/ready) endpoints.

Interactive API documentation is available at `http://127.0.0.1:8000/docs` in development, test and staging. It is intentionally disabled in production.
