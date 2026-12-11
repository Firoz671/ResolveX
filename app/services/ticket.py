from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app.models.ticket import Ticket, TicketStatus
from app.models.ticket_category import TicketCategory
from app.models.user import User, UserRole
from app.schemas.ticket import TicketCreate, TicketUpdate


class TicketError(Exception):
    """Base class for ticket-domain errors."""


class TicketNotFoundError(TicketError):
    """Raised when a ticket is missing or not visible to the current user."""


class TicketCategoryNotFoundError(TicketError):
    """Raised when a ticket references a category that does not exist."""


class InactiveTicketCategoryError(TicketError):
    """Raised when a ticket references a category that is not active."""


class TicketEditForbiddenError(TicketError):
    """Raised when a user's role is not allowed to edit ticket content."""


class TicketNotEditableError(TicketError):
    """Raised when a ticket's current status does not allow a customer edit."""


class AssignedAgentNotFoundError(TicketError):
    """Raised when an assignment targets a user that does not exist."""


class InvalidAssignedAgentError(TicketError):
    """Raised when an assignment targets a user without the agent role."""


def _get_active_category(db: Session, category_id: int) -> TicketCategory:
    category = db.get(TicketCategory, category_id)
    if category is None:
        raise TicketCategoryNotFoundError("Ticket category not found")
    if not category.is_active:
        raise InactiveTicketCategoryError("Ticket category is inactive")
    return category


def _get_assignable_agent(db: Session, agent_id: int) -> User:
    agent = db.get(User, agent_id)
    if agent is None:
        raise AssignedAgentNotFoundError("Assigned agent not found")
    if agent.role != UserRole.AGENT.value:
        raise InvalidAssignedAgentError("Assigned agent must have the agent role")
    return agent


def _visibility_criterion(user: User):
    if user.role == UserRole.ADMIN.value:
        return None
    if user.role == UserRole.AGENT.value:
        return Ticket.assigned_agent_id == user.id
    if user.role == UserRole.CUSTOMER.value:
        return Ticket.customer_id == user.id
    return false()


def _get_accessible_ticket(db: Session, ticket_id: int, user: User) -> Ticket:
    statement = select(Ticket).where(Ticket.id == ticket_id)
    criterion = _visibility_criterion(user)
    if criterion is not None:
        statement = statement.where(criterion)

    ticket = db.scalar(statement)
    if ticket is None:
        raise TicketNotFoundError("Ticket not found")
    return ticket


def create_ticket(db: Session, customer: User, payload: TicketCreate) -> Ticket:
    category = _get_active_category(db, payload.category_id)

    ticket = Ticket(
        title=payload.title,
        description=payload.description,
        customer_id=customer.id,
        category_id=category.id,
    )
    db.add(ticket)
    db.commit()
    db.refresh(ticket)
    return ticket


def list_tickets(db: Session, user: User, skip: int, limit: int) -> list[Ticket]:
    statement = select(Ticket)
    criterion = _visibility_criterion(user)
    if criterion is not None:
        statement = statement.where(criterion)

    statement = (
        statement.order_by(Ticket.created_at.desc(), Ticket.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(statement).all())


def get_ticket(db: Session, ticket_id: int, user: User) -> Ticket:
    return _get_accessible_ticket(db, ticket_id, user)


def list_assigned_tickets(
    db: Session, agent: User, skip: int, limit: int
) -> list[Ticket]:
    statement = (
        select(Ticket)
        .where(Ticket.assigned_agent_id == agent.id)
        .order_by(Ticket.created_at.desc(), Ticket.id.desc())
        .offset(skip)
        .limit(limit)
    )
    return list(db.scalars(statement).all())


def assign_ticket(
    db: Session, ticket_id: int, assigned_agent_id: int | None
) -> Ticket:
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise TicketNotFoundError("Ticket not found")

    if assigned_agent_id is None:
        ticket.assigned_agent = None
    else:
        ticket.assigned_agent = _get_assignable_agent(db, assigned_agent_id)

    db.commit()
    db.refresh(ticket)
    return ticket


def update_ticket(
    db: Session, ticket_id: int, payload: TicketUpdate, user: User
) -> Ticket:
    ticket = _get_accessible_ticket(db, ticket_id, user)

    if user.role not in (UserRole.ADMIN.value, UserRole.CUSTOMER.value):
        raise TicketEditForbiddenError(
            "Only customers and administrators can edit ticket content"
        )

    if (
        user.role == UserRole.CUSTOMER.value
        and ticket.status != TicketStatus.OPEN.value
    ):
        raise TicketNotEditableError("Only open tickets can be edited")

    changes = payload.model_dump(exclude_unset=True)

    if "category_id" in changes:
        category = _get_active_category(db, changes["category_id"])
        ticket.category_id = category.id
    if "title" in changes:
        ticket.title = changes["title"]
    if "description" in changes:
        ticket.description = changes["description"]

    db.commit()
    db.refresh(ticket)
    return ticket
