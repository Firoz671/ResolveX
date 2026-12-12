from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import Ticket, TicketCategory, TicketMessage, User, UserRole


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


def test_message_relationships_and_defaults(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)

    first = TicketMessage(
        ticket=ticket,
        author=customer,
        body="I still cannot log in.",
    )
    second = TicketMessage(
        ticket=ticket,
        author=agent,
        body="Please try resetting your password.",
    )
    db_session.add_all([first, second])
    db_session.commit()
    db_session.refresh(first)
    db_session.expire(ticket)

    assert first.id is not None
    assert first.ticket_id == ticket.id
    assert first.author_id == customer.id
    assert first.body == "I still cannot log in."
    assert first.created_at is not None
    assert first.ticket == ticket
    assert first.author == customer
    assert [message.id for message in ticket.messages] == [first.id, second.id]
    assert first in customer.authored_messages
    assert second in agent.authored_messages


def test_message_body_must_not_be_blank(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)

    for body in ("", "   "):
        db_session.add(TicketMessage(ticket=ticket, author=customer, body=body))
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()


@pytest.mark.parametrize("column", ["ticket_id", "author_id"])
def test_message_foreign_keys_are_enforced(db_session, column):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)
    values = {
        "ticket_id": ticket.id,
        "author_id": customer.id,
        "body": "Foreign key test",
        "created_at": datetime.now(timezone.utc),
    }
    values[column] = 999_999

    with pytest.raises(IntegrityError):
        db_session.execute(
            text(
                """
                INSERT INTO ticket_messages (
                    ticket_id, author_id, body, created_at
                ) VALUES (
                    :ticket_id, :author_id, :body, :created_at
                )
                """
            ),
            values,
        )
    db_session.rollback()


def test_deleting_ticket_cascades_messages(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)
    message = TicketMessage(
        ticket=ticket,
        author=customer,
        body="This message is removed with the ticket.",
    )
    db_session.add(message)
    db_session.commit()
    message_id = message.id
    ticket_id = ticket.id

    db_session.execute(text("DELETE FROM tickets WHERE id = :ticket_id"), {"ticket_id": ticket_id})
    db_session.commit()
    db_session.expire_all()

    assert db_session.get(TicketMessage, message_id) is None


def test_deleting_message_author_is_restricted(db_session):
    customer = create_user(db_session, UserRole.CUSTOMER, "customer@example.com")
    agent = create_user(db_session, UserRole.AGENT, "agent@example.com")
    category = create_category(db_session)
    ticket = create_ticket(db_session, customer, category)
    db_session.add(
        TicketMessage(ticket=ticket, author=agent, body="Agent reply")
    )
    db_session.commit()

    with pytest.raises(IntegrityError):
        db_session.delete(agent)
        db_session.commit()
    db_session.rollback()
