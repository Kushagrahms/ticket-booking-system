"""Registration, login and admin seeding."""
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import transaction
from app.errors import ConflictError, UnauthorizedError
from app.models import User
from app.schemas import RegisterIn
from app.security import DUMMY_HASH, hash_password, verify_password


def register_user(db: Session, data: RegisterIn) -> User:
    """Create a normal user. The role is never taken from the request, so nobody can self-promote."""
    try:
        with transaction(db):
            if db.scalar(select(User.id).where(User.email == data.email)) is not None:
                raise ConflictError("Email is already registered")
            user = User(name=data.name, email=data.email, password_hash=hash_password(data.password), role="user")
            db.add(user)
    except IntegrityError as exc:  # two simultaneous sign-ups with the same email
        raise ConflictError("Email is already registered") from exc
    return user


def authenticate(db: Session, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == email))
    password_ok = verify_password(password, user.password_hash if user else DUMMY_HASH)
    if user is None or not password_ok:
        # Same message for both cases so the response doesn't reveal which emails exist.
        raise UnauthorizedError("Incorrect email or password")
    return user


def ensure_admin(db: Session) -> None:
    """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD if configured and not present yet."""
    if not settings.admin_email or not settings.admin_password:
        return
    email = settings.admin_email.lower()
    with transaction(db):
        if db.scalar(select(User.id).where(User.email == email)) is None:
            db.add(User(
                name=settings.admin_name, email=email,
                password_hash=hash_password(settings.admin_password), role="admin",
            ))