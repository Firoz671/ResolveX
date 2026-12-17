import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import (
    InvalidTicketReferenceError,
    Ticket,
    TicketCategory,
    TicketPriority,
    TicketStatus,
    User,
    UserRole,
)


def create_user(db_session, role: UserRole, email: str) -> User:
    user = User(
        full_name=f"{role.value.title()} User",
        email=email,
        hashed_password="not-used-in-model-tests",
        role=role.value,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def create_category(db_session, name: str = "Technical Support") -> TicketCategory:
    category = TicketCategory(name=name, description=f"{name} tickets")
    db_session.add(category)
    db_session.commit()
    db_session.refresh(category)
    return category


def test_create_ticket_category(db_session):
    category = TicketCategory(name="Billing", description="Billing and payments")
    db_session.add(category)
    db_session.commit()
    db_session.refresh(category)

    assert category.id is not None
    assert category.name == "Billing"
    assert category.description == "Billing and payments"
    assert category.is_active is True
    assert category.created_at is not None
    assert category.tickets == []


def test_category_name_must_be_unique(db_session):
    db_session.add(TicketCategory(name="General"))
    db_session.commit()

    db_session.add(TicketCategory(name="General"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_ticket_relationships_and_defaults(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)

    ticket = Ticket(
        title="Unable to log in",
        description="The customer cannot access their account.",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    db_session.refresh(ticket)

    assert ticket.id is not None
    assert ticket.ticket_number.startswith("TKT-")
    assert ticket.status == TicketStatus.OPEN.value
    assert ticket.priority == TicketPriority.MEDIUM.value
    assert ticket.assigned_agent_id is None
    assert ticket.assigned_agent is None
    assert ticket.resolved_at is None
    assert ticket.closed_at is None
    assert ticket.created_at is not None
    assert ticket.updated_at is not None
    assert ticket.customer_id == customer.id
    assert ticket.category_id == category.id
    assert ticket.customer == customer
    assert ticket.category == category
    assert ticket in customer.created_tickets
    assert ticket in category.tickets
    assert agent.assigned_tickets == []

    ticket.assigned_agent = agent
    db_session.commit()
    db_session.expire(agent)

    assert ticket.assigned_agent_id == agent.id
    assert ticket.assigned_agent == agent
    assert ticket in agent.assigned_tickets


def test_ticket_numbers_are_unique(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    category = create_category(db_session)

    first = Ticket(title="First ticket", description="First", customer=customer, category=category)
    second = Ticket(
        title="Second ticket", description="Second", customer=customer, category=category
    )
    db_session.add_all([first, second])
    db_session.commit()

    assert first.ticket_number != second.ticket_number

    duplicate = Ticket(
        ticket_number=first.ticket_number,
        title="Duplicate",
        description="Duplicate ticket number",
        customer=customer,
        category=category,
    )
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


@pytest.mark.parametrize("role", [UserRole.AGENT, UserRole.ADMIN])
def test_ticket_customer_must_have_customer_role(db_session, role):
    invalid_customer = create_user(db_session, role, f"{role.value}@example.com")
    category = create_category(db_session)

    ticket = Ticket(
        title="Invalid customer",
        description="A non-customer user cannot own a ticket.",
        customer=invalid_customer,
        category=category,
    )
    db_session.add(ticket)

    with pytest.raises(InvalidTicketReferenceError, match="customer role"):
        db_session.commit()
    db_session.rollback()


@pytest.mark.parametrize("role", [UserRole.CUSTOMER, UserRole.ADMIN])
def test_assigned_agent_must_have_agent_role(db_session, role):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    invalid_agent = create_user(db_session, role, f"invalid-{role.value}@example.com")
    category = create_category(db_session)

    ticket = Ticket(
        title="Invalid agent",
        description="A non-agent user cannot be assigned.",
        customer=customer,
        category=category,
        assigned_agent=invalid_agent,
    )
    db_session.add(ticket)

    with pytest.raises(InvalidTicketReferenceError, match="agent role"):
        db_session.commit()
    db_session.rollback()


def test_missing_customer_reference_is_rejected(db_session):
    category = create_category(db_session)

    ticket = Ticket(
        title="Missing customer",
        description="The customer does not exist.",
        customer_id=999_999,
        category_id=category.id,
    )
    db_session.add(ticket)

    with pytest.raises(InvalidTicketReferenceError, match="does not exist"):
        db_session.commit()
    db_session.rollback()


def test_sqlite_foreign_keys_are_enforced(db_session):
    if db_session.get_bind().dialect.name != "sqlite":
        pytest.skip("SQLite foreign-key pragma assertion")
    assert db_session.execute(text("PRAGMA foreign_keys")).scalar() == 1

    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                """
                INSERT INTO tickets (
                    ticket_number, title, description, status, priority,
                    category_id, customer_id, created_at, updated_at
                ) VALUES (
                    'TKT-FK-TEST', 'Invalid category', 'Foreign key test',
                    'open', 'low', 999999, :customer_id, :now, :now
                )
                """
            ),
            {"customer_id": customer.id, "now": "2026-12-11 00:00:00"},
        )
    db_session.rollback()


def test_foreign_key_delete_rules(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)
    ticket = Ticket(
        title="Assigned ticket",
        description="Ticket used to verify foreign-key delete behavior.",
        customer=customer,
        category=category,
        assigned_agent=agent,
    )
    db_session.add(ticket)
    db_session.commit()

    db_session.delete(agent)
    db_session.commit()
    db_session.refresh(ticket)
    assert ticket.assigned_agent_id is None

    with pytest.raises(IntegrityError):
        db_session.delete(customer)
        db_session.commit()
    db_session.rollback()

    with pytest.raises(IntegrityError):
        db_session.delete(category)
        db_session.commit()
    db_session.rollback()


def test_missing_category_reference_is_rejected(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")

    ticket = Ticket(
        title="Missing category",
        description="The category does not exist.",
        customer=customer,
        category_id=999_999,
    )
    db_session.add(ticket)

    with pytest.raises(InvalidTicketReferenceError, match="category does not exist"):
        db_session.commit()
    db_session.rollback()


def test_missing_assigned_agent_reference_is_rejected(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    category = create_category(db_session)

    ticket = Ticket(
        title="Missing agent",
        description="The assigned agent does not exist.",
        customer=customer,
        category=category,
        assigned_agent_id=999_999,
    )
    db_session.add(ticket)

    with pytest.raises(InvalidTicketReferenceError, match="assigned agent does not exist"):
        db_session.commit()
    db_session.rollback()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("status", "invalid"),
        ("status", "OPEN"),
        ("priority", "critical"),
        ("priority", "URGENT"),
    ],
)
def test_database_check_constraints_reject_invalid_enums(db_session, field, value):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    category = create_category(db_session)

    ticket = Ticket(
        title="Invalid enum value",
        description="Database check constraints must reject unknown values.",
        customer=customer,
        category=category,
        **{field: value},
    )
    db_session.add(ticket)

    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


@pytest.mark.parametrize("role", ["", "owner", "ADMIN", "superuser"])
def test_database_check_constraint_rejects_invalid_user_roles(db_session, role):
    user = User(
        full_name="Invalid Role",
        email="invalid-role@example.com",
        hashed_password="not-used-in-model-tests",
        role=role,
    )
    db_session.add(user)

    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_assigned_agent_foreign_key_rejects_missing_user(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    category = create_category(db_session)

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                """
                INSERT INTO tickets (
                    ticket_number, title, description, status, priority,
                    category_id, customer_id, assigned_agent_id,
                    created_at, updated_at
                ) VALUES (
                    'TKT-FK-AGENT', 'Missing agent', 'Foreign key test',
                    'open', 'low', :category_id, :customer_id, 999999,
                    :now, :now
                )
                """
            ),
            {
                "category_id": category.id,
                "customer_id": customer.id,
                "now": "2026-12-11 00:00:00",
            },
        )
    db_session.rollback()
