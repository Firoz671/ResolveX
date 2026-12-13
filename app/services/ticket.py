from datetime import datetime, time, timezone

from sqlalchemy import case, false, or_, select
from sqlalchemy.orm import Session

from app.models.ticket import Ticket, TicketPriority, TicketStatus
from app.models.ticket_activity import TicketActivityEventType
from app.models.ticket_category import TicketCategory
from app.models.user import User, UserRole
from app.schemas.ticket import (
    TicketCreate,
    TicketListQuery,
    TicketSortField,
    TicketSortOrder,
    TicketUpdate,
)
from app.services import ticket_activity as ticket_activity_service
from app.services import ticket_notification as ticket_notification_service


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


class TicketStaffActionForbiddenError(TicketError):
    """Raised when a non-staff user attempts a lifecycle or priority change."""


class TicketFilterForbiddenError(TicketError):
    """Raised when a role tries to use filters outside its visibility scope."""


class InvalidTicketStatusTransitionError(TicketError):
    """Raised when a status change is not part of the ticket lifecycle."""


# Valid lifecycle moves. Closed tickets are terminal.
ALLOWED_STATUS_TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    TicketStatus.OPEN: frozenset({TicketStatus.IN_PROGRESS}),
    TicketStatus.IN_PROGRESS: frozenset(
        {TicketStatus.PENDING, TicketStatus.RESOLVED}
    ),
    TicketStatus.PENDING: frozenset(
        {TicketStatus.IN_PROGRESS, TicketStatus.RESOLVED}
    ),
    TicketStatus.RESOLVED: frozenset(
        {TicketStatus.CLOSED, TicketStatus.IN_PROGRESS}
    ),
    TicketStatus.CLOSED: frozenset(),
}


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
    if not agent.is_active:
        raise InvalidAssignedAgentError("Assigned agent must be active")
    return agent


def visibility_criterion(user: User):
    if user.role == UserRole.ADMIN.value:
        return None
    if user.role == UserRole.AGENT.value:
        return Ticket.assigned_agent_id == user.id
    if user.role == UserRole.CUSTOMER.value:
        return Ticket.customer_id == user.id
    return false()


_PRIORITY_SORT_EXPRESSION = case(
    (Ticket.priority == TicketPriority.URGENT.value, 4),
    (Ticket.priority == TicketPriority.HIGH.value, 3),
    (Ticket.priority == TicketPriority.MEDIUM.value, 2),
    (Ticket.priority == TicketPriority.LOW.value, 1),
    else_=0,
)

_SORT_EXPRESSIONS = {
    TicketSortField.CREATED_AT: Ticket.created_at,
    TicketSortField.UPDATED_AT: Ticket.updated_at,
    TicketSortField.PRIORITY: _PRIORITY_SORT_EXPRESSION,
}


def _escape_like(value: str) -> str:
    """Treat user search input as a literal substring, not a LIKE pattern."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _validate_filter_scope(filters: TicketListQuery, user: User) -> None:
    """Reject identity filters that conflict with the caller's visibility scope."""
    if (
        user.role == UserRole.CUSTOMER.value
        and filters.customer_id is not None
        and filters.customer_id != user.id
    ):
        raise TicketFilterForbiddenError(
            "Customers can only filter tickets by their own customer ID"
        )
    if (
        user.role == UserRole.AGENT.value
        and filters.assigned_agent_id is not None
        and filters.assigned_agent_id != user.id
    ):
        raise TicketFilterForbiddenError(
            "Agents can only filter tickets assigned to themselves"
        )


def _apply_ticket_filters(statement, filters: TicketListQuery):
    if filters.search:
        pattern = f"%{_escape_like(filters.search)}%"
        statement = statement.where(
            or_(
                Ticket.ticket_number.ilike(pattern, escape="\\"),
                Ticket.title.ilike(pattern, escape="\\"),
                Ticket.description.ilike(pattern, escape="\\"),
            )
        )

    if filters.status is not None:
        statement = statement.where(Ticket.status == filters.status.value)
    if filters.priority is not None:
        statement = statement.where(Ticket.priority == filters.priority.value)
    if filters.category_id is not None:
        statement = statement.where(Ticket.category_id == filters.category_id)
    if filters.assigned_agent_id is not None:
        if filters.assigned_agent_id == 0:
            statement = statement.where(Ticket.assigned_agent_id.is_(None))
        else:
            statement = statement.where(
                Ticket.assigned_agent_id == filters.assigned_agent_id
            )
    if filters.customer_id is not None:
        statement = statement.where(Ticket.customer_id == filters.customer_id)
    if filters.date_from is not None:
        start = datetime.combine(filters.date_from, time.min, tzinfo=timezone.utc)
        statement = statement.where(Ticket.created_at >= start)
    if filters.date_to is not None:
        end = datetime.combine(filters.date_to, time.max, tzinfo=timezone.utc)
        statement = statement.where(Ticket.created_at <= end)

    return statement


def _get_accessible_ticket(db: Session, ticket_id: int, user: User) -> Ticket:
    statement = select(Ticket).where(Ticket.id == ticket_id)
    criterion = visibility_criterion(user)
    if criterion is not None:
        statement = statement.where(criterion)

    ticket = db.scalar(statement)
    if ticket is None:
        raise TicketNotFoundError("Ticket not found")
    return ticket


def _require_staff(user: User) -> None:
    if user.role not in (UserRole.ADMIN.value, UserRole.AGENT.value):
        raise TicketStaffActionForbiddenError(
            "Only administrators and agents can change ticket status or priority"
        )


def create_ticket(db: Session, customer: User, payload: TicketCreate) -> Ticket:
    category = _get_active_category(db, payload.category_id)
    now = datetime.now(timezone.utc)

    ticket = Ticket(
        title=payload.title,
        description=payload.description,
        customer_id=customer.id,
        category_id=category.id,
        created_at=now,
        updated_at=now,
    )
    try:
        db.add(ticket)
        db.flush()
        activity = ticket_activity_service.record_activity(
            db,
            ticket_id=ticket.id,
            actor=customer,
            event_type=TicketActivityEventType.TICKET_CREATED,
            details={"category_id": category.id},
            created_at=now,
        )
        ticket_notification_service.create_notifications_for_activity(
            db,
            ticket=ticket,
            activity=activity,
            actor=customer,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(ticket)
    return ticket


def list_tickets(
    db: Session,
    user: User,
    skip: int = 0,
    limit: int = 20,
    filters: TicketListQuery | None = None,
) -> list[Ticket]:
    query = filters if filters is not None else TicketListQuery(skip=skip, limit=limit)

    statement = select(Ticket)
    criterion = visibility_criterion(user)
    if criterion is not None:
        statement = statement.where(criterion)

    _validate_filter_scope(query, user)
    statement = _apply_ticket_filters(statement, query)

    sort_expression = _SORT_EXPRESSIONS[query.sort_by]
    if query.sort_order is TicketSortOrder.ASC:
        statement = statement.order_by(
            sort_expression.asc(), Ticket.id.asc()
        )
    else:
        statement = statement.order_by(
            sort_expression.desc(), Ticket.id.desc()
        )

    statement = statement.offset(query.skip).limit(query.limit)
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
    db: Session,
    ticket_id: int,
    assigned_agent_id: int | None,
    actor: User,
) -> Ticket:
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise TicketNotFoundError("Ticket not found")

    previous_agent_id = ticket.assigned_agent_id
    if assigned_agent_id is None:
        assigned_agent = None
    else:
        assigned_agent = _get_assignable_agent(db, assigned_agent_id)

    if previous_agent_id == assigned_agent_id:
        db.commit()
        db.refresh(ticket)
        return ticket

    now = datetime.now(timezone.utc)
    try:
        ticket.assigned_agent = assigned_agent
        ticket.updated_at = now
        activity = ticket_activity_service.record_activity(
            db,
            ticket_id=ticket.id,
            actor=actor,
            event_type=TicketActivityEventType.ASSIGNMENT_CHANGED,
            details={
                "from_agent_id": previous_agent_id,
                "to_agent_id": assigned_agent_id,
            },
            created_at=now,
        )
        ticket_notification_service.create_notifications_for_activity(
            db,
            ticket=ticket,
            activity=activity,
            actor=actor,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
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


def update_ticket_status(
    db: Session, ticket_id: int, new_status: TicketStatus, user: User
) -> Ticket:
    _require_staff(user)
    ticket = _get_accessible_ticket(db, ticket_id, user)

    current_status = TicketStatus(ticket.status)
    if new_status not in ALLOWED_STATUS_TRANSITIONS[current_status]:
        raise InvalidTicketStatusTransitionError(
            f"Cannot transition ticket from '{current_status.value}' "
            f"to '{new_status.value}'"
        )

    now = datetime.now(timezone.utc)
    if new_status == TicketStatus.RESOLVED:
        ticket.resolved_at = now
    elif new_status == TicketStatus.CLOSED:
        ticket.closed_at = now
    elif (
        new_status == TicketStatus.IN_PROGRESS
        and current_status == TicketStatus.RESOLVED
    ):
        ticket.resolved_at = None
        ticket.closed_at = None

    try:
        ticket.status = new_status.value
        activity = ticket_activity_service.record_activity(
            db,
            ticket_id=ticket.id,
            actor=user,
            event_type=TicketActivityEventType.STATUS_CHANGED,
            details={
                "from_status": current_status.value,
                "to_status": new_status.value,
            },
            created_at=now,
        )
        ticket_notification_service.create_notifications_for_activity(
            db,
            ticket=ticket,
            activity=activity,
            actor=user,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(ticket)
    return ticket


def update_ticket_priority(
    db: Session, ticket_id: int, new_priority: TicketPriority, user: User
) -> Ticket:
    _require_staff(user)
    ticket = _get_accessible_ticket(db, ticket_id, user)

    previous_priority = ticket.priority
    if previous_priority == new_priority.value:
        db.commit()
        db.refresh(ticket)
        return ticket

    now = datetime.now(timezone.utc)
    try:
        ticket.priority = new_priority.value
        ticket.updated_at = now
        ticket_activity_service.record_activity(
            db,
            ticket_id=ticket.id,
            actor=user,
            event_type=TicketActivityEventType.PRIORITY_CHANGED,
            details={
                "from_priority": previous_priority,
                "to_priority": new_priority.value,
            },
            created_at=now,
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(ticket)
    return ticket
