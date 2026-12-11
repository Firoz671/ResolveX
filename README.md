# ResolveX API

Helpdesk & Customer Support Management API.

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

## Setup (Windows PowerShell)

```powershell
py -3.14 -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Put the generated value in `SECRET_KEY` inside `.env`.

Run migrations and start the API:

```powershell
alembic upgrade head
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs

## Create an initial admin

```powershell
python -m app.create_admin
```

The script prompts for name, email and password. Keep the admin credentials secure.

## Tests

```powershell
pytest -q
```

## API endpoints

- `GET /api/v1/health`
- `POST /api/v1/auth/register`
- `POST /api/v1/auth/login` (OAuth2 form: username=email, password=password)
- `GET /api/v1/auth/me`
- `GET /api/v1/users` (Admin only)
- `GET /api/v1/users/{user_id}` (Admin only)
- `POST /api/v1/tickets` (Customer only)
- `GET /api/v1/tickets` (Customers: own; Agents: assigned; Admins: all)
  - Optional query parameters: `search`, `status`, `priority`, `category_id`, `assigned_agent_id`, `customer_id`, `date_from`, `date_to`, `sort_by`, `sort_order`, `skip`, `limit`
  - `search` matches ticket number, title and description (case-insensitive)
  - `date_from` and `date_to` are inclusive UTC dates
  - `assigned_agent_id=0` returns unassigned tickets
  - `sort_by` is one of `created_at`, `updated_at`, `priority`; `sort_order` is `asc` or `desc`
  - Pagination defaults to `skip=0&limit=20`; maximum `limit` is 100
- `GET /api/v1/tickets/assigned?skip=0&limit=20` (Agents only)
- `GET /api/v1/tickets/{ticket_id}` (same visibility rules as listing)
- `PATCH /api/v1/tickets/{ticket_id}` (Customers: own open tickets; Admins: any ticket)
- `PATCH /api/v1/tickets/{ticket_id}/assign` (Admin only; `assigned_agent_id` may be null to unassign)
- `PATCH /api/v1/tickets/{ticket_id}/status` (Admins: any ticket; Agents: assigned tickets only)
- `PATCH /api/v1/tickets/{ticket_id}/priority` (Admins: any ticket; Agents: assigned tickets only)

Public registration always creates a Customer. Admin and Agent accounts must be provisioned by an administrator; Phase 1 includes a CLI for the initial Admin.
