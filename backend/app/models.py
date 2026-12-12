"""Database tables. Business-critical rules are also enforced as CHECK/UNIQUE constraints,
so even a bug in the application code cannot store invalid data."""
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(10), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_events_price"),
        CheckConstraint("seats_available >= 0", name="ck_events_seats_not_negative"),
        CheckConstraint("seats_available <= total_seats", name="ck_events_seats_within_total"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(50), unique=True)  # unique event code (stored upper-case)
    name: Mapped[str] = mapped_column(String(100))
    venue: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(50), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    total_seats: Mapped[int] = mapped_column()
    seats_available: Mapped[int] = mapped_column()  # confirmed bookings already subtracted


class Booking(Base):
    __tablename__ = "bookings"
    __table_args__ = (
        CheckConstraint("tickets >= 1", name="ck_bookings_tickets"),
        CheckConstraint("status IN ('confirmed', 'cancelled')", name="ck_bookings_status"),
        # Same user + same key can only ever produce one booking (protects against double-clicks/retries).
        UniqueConstraint("user_id", "idempotency_key", name="uq_bookings_user_idempotency"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    tickets: Mapped[int] = mapped_column()
    total_price: Mapped[Decimal] = mapped_column(Numeric(16, 2))  # price at booking time x tickets
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(10), default="confirmed")
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True)

    event: Mapped[Event] = relationship()


class SeatHold(Base):
    """Temporary reservation of tickets while a user completes booking. One hold per user per event."""

    __tablename__ = "seat_holds"
    __table_args__ = (
        CheckConstraint("quantity >= 1", name="ck_holds_quantity"),
        UniqueConstraint("user_id", "event_id", name="uq_holds_user_event"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    event_id: Mapped[int] = mapped_column(ForeignKey("events.id"), index=True)
    quantity: Mapped[int] = mapped_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))