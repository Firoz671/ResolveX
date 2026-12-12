# ResolveX API

Helpdesk & Customer Support Management API built with FastAPI, SQLAlchemy 2.0,
SQLite, Alembic, JWT authentication and Argon2 password hashing.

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
| List users | No | No | Yes |

- Public registration always creates a **Customer** account.
- There is no user-management API yet. `python -m app.create_admin` creates the
  initial administrator. Agent and additional admin accounts must be provisioned
  as an operational database/script step.
- Every API endpoint except `GET /api/v1/health`, `POST /api/v1/auth/register`
  and `POST /api/v1/auth/login` requires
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

```powershell
py -3.14 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Put the generated value in `SECRET_KEY` inside `.env`. Do not commit `.env`.
For production, set `DEBUG=False`.

Run migrations and start the API:

```powershell
alembic upgrade head
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs

The `ticket_categories` table is seeded by the Phase 2 migration with
`General`, `Technical Support`, `Billing` and `Account Issues`. Tickets can only
reference an existing active category.

## Create an initial admin

```powershell
python -m app.create_admin
```

The script prompts for name, email and password. Keep the admin credentials secure.

## Tests

```powershell
pytest -q
```

The suite currently contains 300 tests covering authentication, role visibility,
creation, editing, assignment, lifecycle transitions, priority updates, search,
filters, sorting, pagination, ticket conversations, internal notes, invalid
input, database constraints and complete end-to-end workflows.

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

- `GET /api/v1/health` — public; returns `{"status": "healthy", ...}`.

### Authentication

- `POST /api/v1/auth/register` — public.
  - Body: `full_name` (2-120 chars), `email`, `password` (8-128 chars).
  - Creates a Customer only. Returns **201** with the user.
  - **409** if the email already exists; **422** for invalid input.
- `POST /api/v1/auth/login` — public OAuth2 password form
  (`username` = email, `password` = password).
  - **200**: `{"access_token": "...", "token_type": "bearer"}`.
  - **401** for invalid credentials; **403** for an inactive account.
- `GET /api/v1/auth/me` — authenticated.
  - **200** with the current user; **401** for a missing, invalid, expired or
    inactive-user token.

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

## Error status codes

- **401 Unauthorized** — missing, malformed, invalid, expired or inactive-user
  token.
- **403 Forbidden** — authenticated but the role or filter scope is not allowed,
  or a Customer attempts to access internal notes.
- **404 Not Found** — missing resource, a ticket outside the caller's
  visibility scope, or an internal note requested by an unassigned Agent.
- **409 Conflict** — invalid ticket status transition, a customer editing a
  ticket that is no longer open, or posting a message to a closed ticket.
- **422 Unprocessable Content** — schema validation failure, invalid enum value,
  inactive category, or invalid assignment target.

## Security notes

- Generate a unique `SECRET_KEY` for every environment and never commit `.env`.
- If `.env` was previously tracked, untrack it (`git rm --cached .env`), rotate
  the secret and purge it from repository history before sharing the repository.
- If a secret key is exposed, rotate it immediately; existing JWTs become invalid.
- Keep `DEBUG=False` in production.
- Ticket visibility is enforced in the service layer for listing, detail and all
  staff actions; agents cannot act on unassigned or another agent's tickets.
- Internal notes are staff-only and enforced in both the route dependency and
  the dedicated service; they are stored separately from public messages and
  are never exposed through customer-facing ticket or message responses.
- Search input is parameterised and LIKE wildcards are escaped; no raw SQL is
  built from user input.
