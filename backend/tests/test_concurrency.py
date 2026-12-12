"""Races between simultaneous requests. Each thread uses its own database session, like real traffic."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal

from app.clock import utcnow
from app.database import SessionLocal
from app.errors import ConflictError
from app.models import Booking, Event, User
from app.services.bookings import book_tickets, cancel_booking


def _seed(seats: int, user_count: int):
    with SessionLocal() as db:
        event = Event(
            code="RACE-1", name="Race", venue="Track", category="sports", starts_at=utcnow() + timedelta(days=1),
            price=Decimal("100.00"), total_seats=seats, seats_available=seats,
        )
        users = [User(name=f"u{i}", email=f"u{i}@test.io", password_hash="x", role="user") for i in range(user_count)]
        db.add(event)
        db.add_all(users)
        db.commit()
        return event.id, [u.id for u in users]


def _run_parallel(worker, items):
    with ThreadPoolExecutor(max_workers=len(items)) as pool:
        return list(pool.map(worker, items))


def _seats_left(event_id: int) -> int:
    with SessionLocal() as db:
        return db.get(Event, event_id).seats_available


def test_parallel_single_ticket_bookings_never_oversell():
    event_id, user_ids = _seed(seats=5, user_count=20)

    def worker(user_id):
        with SessionLocal() as db:
            try:
                book_tickets(db, db.get(User, user_id), event_id, 1)
                return "ok"
            except ConflictError:
                return "sold_out"

    results = _run_parallel(worker, user_ids)
    assert results.count("ok") == 5 and results.count("sold_out") == 15
    assert _seats_left(event_id) == 0
    with SessionLocal() as db:
        assert db.query(Booking).count() == 5


def test_parallel_multi_ticket_bookings_respect_capacity():
    event_id, user_ids = _seed(seats=3, user_count=12)

    def worker(user_id):
        with SessionLocal() as db:
            try:
                book_tickets(db, db.get(User, user_id), event_id, 2)
                return "ok"
            except ConflictError:
                return "no"

    results = _run_parallel(worker, user_ids)
    assert results.count("ok") == 1  # 3 seats can serve only one party of 2
    assert _seats_left(event_id) == 1


def test_parallel_requests_with_same_idempotency_key_create_one_booking():
    event_id, user_ids = _seed(seats=10, user_count=1)

    def worker(_):
        with SessionLocal() as db:
            booking, created = book_tickets(db, db.get(User, user_ids[0]), event_id, 2, "same-key")
            return created

    results = _run_parallel(worker, range(8))
    assert results.count(True) == 1
    assert _seats_left(event_id) == 8
    with SessionLocal() as db:
        assert db.query(Booking).count() == 1


def test_parallel_cancellations_restore_seats_only_once():
    event_id, user_ids = _seed(seats=5, user_count=1)
    with SessionLocal() as db:
        user = db.get(User, user_ids[0])
        booking, _ = book_tickets(db, user, event_id, 2)
        booking_id = booking.id
    assert _seats_left(event_id) == 3

    def worker(_):
        with SessionLocal() as db:
            try:
                cancel_booking(db, db.get(User, user_ids[0]), booking_id)
                return "cancelled"
            except ConflictError:
                return "already"

    results = _run_parallel(worker, range(6))
    assert results.count("cancelled") == 1
    assert _seats_left(event_id) == 5