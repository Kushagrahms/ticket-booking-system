"""Engine, session factory and the transaction helper used by every write operation."""
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


def _normalise_url(url: str) -> str:
    """Hosts like Render/Neon hand out postgres:// or postgresql:// URLs; SQLAlchemy needs a driver."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


engine = create_engine(_normalise_url(settings.database_url), pool_pre_ping=True)
# expire_on_commit=False keeps objects readable after commit, so responses need no extra queries.
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one session per request. Closing without commit rolls back."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def transaction(db: Session) -> Iterator[Session]:
    """All-or-nothing unit of work: commit if the block finishes, roll back on ANY exception.

    This is the 'revert to the original state' guarantee: nothing written inside the
    block becomes visible unless the whole block succeeds.
    """
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise