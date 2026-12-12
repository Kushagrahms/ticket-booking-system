"""Event management and search."""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Sequence

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.database import transaction
from app.errors import BadRequestError, ConflictError, NotFoundError
from app.models import Booking, Event, SeatHold
from app.schemas import EventCreate, EventOut

UNIQUE_VIOLATION = "23505"  # PostgreSQL error code for a unique-constraint failure


def _is_unique_violation(exc: IntegrityError) -> bool:
    return getattr(exc.orig, "pgcode", None) == UNIQUE_VIOLATION


def lock_event(db: Session, event_id: int) -> Event:
    """Fetch an event and lock its row until the transaction ends.

    Every operation that changes seats (book, cancel, hold, add seats) takes this lock first,
    so concurrent requests for the same event are processed one at a time: no overselling.
    """
    event = db.scalar(select(Event).where(Event.id == event_id).with_for_update())
    if event is None:
        raise NotFoundError("Event not found")
    return event


def get_event(db: Session, event_id: int) -> Event:
    event = db.get(Event, event_id)
    if event is None:
        raise NotFoundError("Event not found")
    return event


def active_hold_totals(db: Session, event_ids: Sequence[int], now: datetime) -> dict[int, int]:
    """Tickets currently reserved by unexpired holds, per event."""
    if not event_ids:
        return {}
    rows = db.execute(
        select(SeatHold.event_id, func.sum(SeatHold.quantity))
        .where(SeatHold.event_id.in_(event_ids), SeatHold.expires_at > now)
        .group_by(SeatHold.event_id)
    ).all()
    return {event_id: int(total) for event_id, total in rows}


def present_events(db: Session, events: Sequence[Event]) -> list[EventOut]:
    held = active_hold_totals(db, [e.id for e in events], utcnow())
    result = []
    for event in events:
        on_hold = held.get(event.id, 0)
        result.append(EventOut.model_validate(event).model_copy(update={
            "seats_on_hold": on_hold,
            "seats_bookable": max(event.seats_available - on_hold, 0),
        }))
    return result


def create_event(db: Session, data: EventCreate) -> Event:
    # Past dates are allowed on purpose: admins may back-fill events, and it lets tests cover "past event" rules.
    try:
        with transaction(db):
            if db.scalar(select(Event.id).where(Event.code == data.code)) is not None:
                raise ConflictError(f"Event code '{data.code}' already exists")
            event = Event(
                code=data.code, name=data.name, venue=data.venue, category=data.category,
                description=data.description, image_url=data.image_url, starts_at=data.starts_at,
                price=data.price, total_seats=data.seats_available, seats_available=data.seats_available,
            )
            db.add(event)
            db.flush()  # surfaces a duplicate-code race from a simultaneous request
    except IntegrityError as exc:
        if _is_unique_violation(exc):
            raise ConflictError(f"Event code '{data.code}' already exists") from exc
        raise
    return event


def update_event(db: Session, event_id: int, changes: dict) -> Event:
    try:
        with transaction(db):
            event = lock_event(db, event_id)
            new_code = changes.get("code")
            if new_code and new_code != event.code:
                if db.scalar(select(Event.id).where(Event.code == new_code)) is not None:
                    raise ConflictError(f"Event code '{new_code}' already exists")
            for field, value in changes.items():
                setattr(event, field, value)
            db.flush()
    except IntegrityError as exc:
        if _is_unique_violation(exc):
            raise ConflictError("Event code already exists") from exc
        raise
    return event


def delete_event(db: Session, event_id: int) -> None:
    with transaction(db):
        event = lock_event(db, event_id)
        booking_count = db.scalar(select(func.count()).select_from(Booking).where(Booking.event_id == event_id))
        if booking_count:
            # Keeps booking history intact; cancel/refund flows would handle this in a real product.
            raise ConflictError("Event has bookings and cannot be deleted")
        db.execute(delete(SeatHold).where(SeatHold.event_id == event_id))
        db.delete(event)


def add_seats(db: Session, event_id: int, seats: int) -> Event:
    with transaction(db):
        event = lock_event(db, event_id)
        event.total_seats += seats
        event.seats_available += seats
    return event


def _as_aware(value: datetime | None) -> datetime | None:
    """Treat a timezone-less search date as UTC rather than guessing the server's zone."""
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _contains(column, term: str):
    """Case-insensitive 'contains' with LIKE wildcards escaped, so searching '%' matches a literal '%'."""
    escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return column.ilike(f"%{escaped}%", escape="\\")


def search_events(
    db: Session, *, name: str | None = None, venue: str | None = None, category: str | None = None,
    date_from: datetime | None = None, date_to: datetime | None = None,
    min_price: Decimal | None = None, max_price: Decimal | None = None,
    limit: int = 50, offset: int = 0,
) -> list[Event]:
    """Upcoming events only (already-started events are never listed), soonest first."""
    date_from, date_to = _as_aware(date_from), _as_aware(date_to)
    if date_from and date_to and date_from > date_to:
        raise BadRequestError("date_from must not be after date_to")
    if min_price is not None and max_price is not None and min_price > max_price:
        raise BadRequestError("min_price must not be greater than max_price")

    stmt = select(Event).where(Event.starts_at > utcnow())
    if name:
        stmt = stmt.where(_contains(Event.name, name))
    if venue:
        stmt = stmt.where(_contains(Event.venue, venue))
    if category:
        stmt = stmt.where(func.lower(Event.category) == category.lower())
    if date_from:
        stmt = stmt.where(Event.starts_at >= date_from)
    if date_to:
        stmt = stmt.where(Event.starts_at <= date_to)
    if min_price is not None:
        stmt = stmt.where(Event.price >= min_price)
    if max_price is not None:
        stmt = stmt.where(Event.price <= max_price)
    stmt = stmt.order_by(Event.starts_at, Event.id).limit(limit).offset(offset)
    return list(db.scalars(stmt))