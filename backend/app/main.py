"""FastAPI application entry point."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app import models  # noqa: F401  (importing registers the tables on Base.metadata)
from app.config import settings
from app.database import Base, SessionLocal, engine
from app.errors import AppError
from app.routers import auth, bookings, events
from app.services.auth import ensure_admin


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Creates missing tables. A migration tool (Alembic) is the next step for schema changes in production.
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        ensure_admin(db)
    yield


app = FastAPI(title="Ticket Booking API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(AppError)
async def handle_app_error(_request: Request, exc: AppError):
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/health", tags=["meta"])
def health():
    """Used by hosting platforms to check the app and its database connection are alive."""
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


app.include_router(auth.router)
app.include_router(events.router)
app.include_router(bookings.router)