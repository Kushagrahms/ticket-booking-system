from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.database import get_db
from app.deps import get_current_user, require_admin
from app.models import User
from app.schemas import (
    AddSeatsIn, BookingCreate, BookingOut, EventCreate, EventOut, EventUpdate, HoldCreate, HoldOut,
)
from app.services import bookings as booking_service
from app.services import events as event_service

router = APIRouter(prefix="/api/events", tags=["events"])


@router.get("", response_model=list[EventOut])
def list_events(
    limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
    db: Session = Depends(get_db), _user: User = Depends(get_current_user),
):
    return event_service.present_events(db, event_service.search_events(db, limit=limit, offset=offset))


@router.get("/search", response_model=list[EventOut])
def search_events(
    name: str | None = Query(None, max_length=100), venue: str | None = Query(None, max_length=100),
    category: str | None = Query(None, max_length=50),
    date_from: datetime | None = None, date_to: datetime | None = None,
    min_price: Decimal | None = Query(None, ge=0), max_price: Decimal | None = Query(None, ge=0),
    limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0),
    db: Session = Depends(get_db), _user: User = Depends(get_current_user),
):
    events = event_service.search_events(
        db, name=name, venue=venue, category=category, date_from=date_from, date_to=date_to,
        min_price=min_price, max_price=max_price, limit=limit, offset=offset,
    )
    return event_service.present_events(db, events)


@router.post("", response_model=EventOut, status_code=201)
def create_event(payload: EventCreate, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    event = event_service.create_event(db, payload)
    return event_service.present_events(db, [event])[0]


@router.get("/{event_id}", response_model=EventOut)
def get_event(event_id: int, db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    return event_service.present_events(db, [event_service.get_event(db, event_id)])[0]


@router.put("/{event_id}", response_model=EventOut)
def update_event(
    event_id: int, payload: EventUpdate, db: Session = Depends(get_db), _admin: User = Depends(require_admin),
):
    event = event_service.update_event(db, event_id, payload.model_dump(exclude_unset=True))
    return event_service.present_events(db, [event])[0]


@router.delete("/{event_id}", status_code=204)
def delete_event(event_id: int, db: Session = Depends(get_db), _admin: User = Depends(require_admin)):
    event_service.delete_event(db, event_id)
    return Response(status_code=204)


@router.post("/{event_id}/add-seats", response_model=EventOut)
def add_seats(
    event_id: int, payload: AddSeatsIn, db: Session = Depends(get_db), _admin: User = Depends(require_admin),
):
    event = event_service.add_seats(db, event_id, payload.seats)
    return event_service.present_events(db, [event])[0]


@router.post("/{event_id}/hold", response_model=HoldOut, status_code=201)
def hold_seats(
    event_id: int, payload: HoldCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    hold = booking_service.create_hold(db, user, event_id, payload.quantity)
    out = HoldOut.model_validate(hold)
    out.expires_in_seconds = max(int((hold.expires_at - utcnow()).total_seconds()), 0)
    return out


@router.delete("/{event_id}/hold", status_code=204)
def release_hold(event_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    booking_service.release_hold(db, user, event_id)
    return Response(status_code=204)


@router.post("/{event_id}/book", response_model=BookingOut, status_code=201)
def book_event(
    event_id: int, payload: BookingCreate, response: Response,
    idempotency_key: str | None = Header(default=None, max_length=100),  # header: Idempotency-Key
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    booking, created = booking_service.book_tickets(db, user, event_id, payload.tickets, idempotency_key)
    if not created:
        response.status_code = 200  # replay of an earlier identical request
    return booking_service.present_booking(booking)