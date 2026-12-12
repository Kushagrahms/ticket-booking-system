from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.database import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas import BookingOut
from app.services import bookings as booking_service

router = APIRouter(prefix="/api/bookings", tags=["bookings"])


@router.get("/me", response_model=list[BookingOut])
def my_bookings(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    now = utcnow()
    return [booking_service.present_booking(b, now) for b in booking_service.list_user_bookings(db, user)]


@router.post("/{booking_id}/cancel", response_model=BookingOut)
def cancel_booking(booking_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return booking_service.present_booking(booking_service.cancel_booking(db, user, booking_id))