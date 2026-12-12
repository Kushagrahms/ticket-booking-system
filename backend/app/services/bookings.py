"""Seat holds, booking and cancellation. Every function is one atomic transaction."""
from datetime import datetime, timedelta

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.clock import utcnow
from app.config import settings
from app.database import transaction
from app.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.models import Booking, Event, SeatHold, User
from app.schemas import BookingOut
from app.services.events import lock_event


def _ensure_bookable(event: Event, now: datetime) -> None:
    if event.starts_at <= now:
        raise BadRequestError("Event has already started")


def _held_by_others(db: Session, event_id: int, user_id: int, now: datetime) -> int:
    """Tickets reserved by OTHER users' unexpired holds. A user's own hold never blocks themselves."""
    total = db.scalar(
        select(func.coalesce(func.sum(SeatHold.quantity), 0)).where(
            SeatHold.event_id == event_id, SeatHold.user_id != user_id, SeatHold.expires_at > now
        )
    )
    return int(total)


def create_hold(db: Session, user: User, event_id: int, quantity: int) -> SeatHold:
    now = utcnow()
    with transaction(db):
        event = lock_event(db, event_id)
        _ensure_bookable(event, now)
        # Drop expired holds (housekeeping) and this user's previous hold (a new hold replaces it).
        db.execute(delete(SeatHold).where(
            SeatHold.event_id == event_id,
            or_(SeatHold.user_id == user.id, SeatHold.expires_at <= now),
        ))
        free = event.seats_available - _held_by_others(db, event_id, user.id, now)
        if quantity > free:
            raise ConflictError(f"Only {max(free, 0)} seats can be held right now")
        hold = SeatHold(
            user_id=user.id, event_id=event_id, quantity=quantity,
            expires_at=now + timedelta(seconds=settings.hold_seconds),
        )
        db.add(hold)
    return hold


def release_hold(db: Session, user: User, event_id: int) -> None:
    """Safe to call when no hold exists."""
    with transaction(db):
        db.execute(delete(SeatHold).where(SeatHold.event_id == event_id, SeatHold.user_id == user.id))


def _new_booking(user: User, event: Event, tickets: int, idempotency_key: str | None, now: datetime) -> Booking:
    # Price is copied now, so later price edits never change what this user paid.
    return Booking(
        user_id=user.id, event=event, tickets=tickets, total_price=event.price * tickets,
        booked_at=now, status="confirmed", idempotency_key=idempotency_key,
    )


def book_tickets(
    db: Session, user: User, event_id: int, tickets: int, idempotency_key: str | None = None
) -> tuple[Booking, bool]:
    """Book tickets. Returns (booking, created). created=False means an idempotent replay.

    Steps (all inside one transaction, so a failure anywhere restores the original state):
    lock event -> idempotency check -> not started -> enough seats -> decrement -> insert booking.
    """
    if tickets < 1:
        raise BadRequestError("Tickets must be a whole number of at least 1")
    now = utcnow()
    with transaction(db):
        event = lock_event(db, event_id)

        if idempotency_key:
            existing = db.scalar(select(Booking).where(
                Booking.user_id == user.id, Booking.idempotency_key == idempotency_key))
            if existing is not None:
                if existing.event_id != event_id or existing.tickets != tickets:
                    raise ConflictError("Idempotency-Key was already used for a different request")
                return existing, False

        _ensure_bookable(event, now)
        free = event.seats_available - _held_by_others(db, event_id, user.id, now)
        if tickets > free:
            raise ConflictError(f"Only {max(free, 0)} seats are available")

        event.seats_available -= tickets
        db.flush()  # send the UPDATE now so a later failure proves the rollback restores it
        booking = _new_booking(user, event, tickets, idempotency_key, now)
        db.add(booking)
        db.execute(delete(SeatHold).where(SeatHold.event_id == event_id, SeatHold.user_id == user.id))
    return booking, True


def cancel_booking(db: Session, user: User, booking_id: int) -> Booking:
    now = utcnow()
    with transaction(db):
        # Lock the booking first: two simultaneous cancels of it can never both succeed.
        booking = db.scalar(select(Booking).where(Booking.id == booking_id).with_for_update())
        if booking is None:
            raise NotFoundError("Booking not found")
        if booking.user_id != user.id:
            raise ForbiddenError("You can only cancel your own bookings")
        if booking.status == "cancelled":
            raise ConflictError("Booking is already cancelled")
        event = lock_event(db, booking.event_id)
        if event.starts_at <= now:
            raise BadRequestError("Cannot cancel after the event has started")
        event.seats_available += booking.tickets  # tickets go back to the pool
        booking.status = "cancelled"
        booking.cancelled_at = now
    return booking


def list_user_bookings(db: Session, user: User) -> list[Booking]:
    stmt = (
        select(Booking).where(Booking.user_id == user.id)
        .options(joinedload(Booking.event))
        .order_by(Booking.booked_at.desc(), Booking.id.desc())
    )
    return list(db.scalars(stmt))


def present_booking(booking: Booking, now: datetime | None = None) -> BookingOut:
    now = now or utcnow()
    out = BookingOut.model_validate(booking)
    out.can_cancel = booking.status == "confirmed" and booking.event.starts_at > now
    return out