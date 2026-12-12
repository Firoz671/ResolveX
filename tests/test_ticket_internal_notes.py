from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import (
    Ticket,
    TicketCategory,
    TicketInternalNote,
    TicketMessage,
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


def create_ticket(db_session, customer: User, category: TicketCategory) -> Ticket:
    ticket = Ticket(
        title="Unable to log in",
        description="The customer cannot access their account.",
        customer=customer,
        category=category,
    )
    db_session.add(ticket)
    db_session.commit()
    db_session.refresh(ticket)
    return ticket


def test_internal_note_relationships_and_defaults(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    admin = create_user(db_session, UserRole.ADMIN, "admin@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)

    first = TicketInternalNote(
        ticket=ticket,
        author=agent,
        body="Customer is on the legacy billing plan.",
    )
    second = TicketInternalNote(
        ticket=ticket,
        author=admin,
        body="Escalated to the platform team.",
    )
    db_session.add_all([first, second])
    db_session.commit()
    db_session.refresh(first)
    db_session.refresh(second)
    db_session.expire(ticket)
    db_session.expire(agent)
    db_session.expire(admin)

    assert first.id is not None
    assert first.ticket_id == ticket.id
    assert first.author_id == agent.id
    assert first.body == "Customer is on the legacy billing plan."
    assert first.created_at is not None
    assert first.ticket == ticket
    assert first.author == agent
    assert second.author == admin
    assert [note.id for note in ticket.internal_notes] == [first.id, second.id]
    assert first in agent.authored_internal_notes
    assert second in admin.authored_internal_notes
    assert agent.authored_messages == []
    assert admin.authored_messages == []


def test_internal_notes_and_messages_are_separate_collections(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)

    note = TicketInternalNote(
        ticket=ticket,
        author=agent,
        body="Internal context that customers must not see.",
    )
    message = TicketMessage(
        ticket=ticket,
        author=customer,
        body="Public conversation message.",
    )
    db_session.add_all([note, message])
    db_session.commit()
    db_session.expire(ticket)
    db_session.expire(agent)

    assert ticket.messages == [message]
    assert ticket.internal_notes == [note]
    assert agent.authored_internal_notes == [note]
    assert agent.authored_messages == []
    assert note.id is not None
    assert message.id is not None


def test_internal_note_body_must_not_be_blank(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)

    for body in ("", "   "):
        db_session.add(
            TicketInternalNote(ticket=ticket, author=agent, body=body)
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()


@pytest.mark.parametrize("column", ["ticket_id", "author_id"])
def test_internal_note_foreign_keys_are_enforced(db_session, column):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)
    values = {
        "ticket_id": ticket.id,
        "author_id": agent.id,
        "body": "Foreign key test",
        "created_at": datetime.now(timezone.utc),
    }
    values[column] = 999_999

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                """
                INSERT INTO ticket_internal_notes (
                    ticket_id, author_id, body, created_at
                ) VALUES (
                    :ticket_id, :author_id, :body, :created_at
                )
                """
            ),
            values,
        )
    db_session.rollback()


def test_deleting_ticket_cascades_internal_notes(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)
    note = TicketInternalNote(
        ticket=ticket,
        author=agent,
        body="This note is removed with the ticket.",
    )
    db_session.add(note)
    db_session.commit()
    note_id = note.id
    ticket_id = ticket.id

    db_session.execute(
        text("DELETE FROM tickets WHERE id = :ticket_id"),
        {"ticket_id": ticket_id},
    )
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(TicketInternalNote, note_id) is None


def test_deleting_internal_note_author_is_restricted(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)
    db_session.add(
        TicketInternalNote(ticket=ticket, author=agent, body="Agent note")
    )
    db_session.commit()

    with pytest.raises(IntegrityError):
        db_session.delete(agent)
        db_session.commit()
    db_session.rollback()
