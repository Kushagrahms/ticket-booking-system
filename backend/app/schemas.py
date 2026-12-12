"""Request/response models. Validation here is the first gate; the database constraints are the last."""
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import (
    AwareDatetime, BaseModel, ConfigDict, EmailStr, Field, StrictInt, StringConstraints,
    field_validator, model_validator,
)

Text100 = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
EventCode = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, min_length=1, max_length=50)]
Category = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=1, max_length=50)]
Price = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]


def _check_image_url(value: str | None) -> str | None:
    if value is not None and not value.startswith(("http://", "https://")):
        raise ValueError("image_url must start with http:// or https://")
    return value


# ---------- auth ----------
class RegisterIn(BaseModel):
    name: Text100
    email: EmailStr
    password: str = Field(min_length=8)

    @field_validator("email")
    @classmethod
    def _lower_email(cls, v: str) -> str:
        return v.lower()

    @field_validator("password")
    @classmethod
    def _bcrypt_limit(cls, v: str) -> str:
        # bcrypt silently ignores bytes past 72, so reject instead of truncating.
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 bytes")
        return v


class LoginIn(BaseModel):
    email: EmailStr
    password: str

    @field_validator("email")
    @classmethod
    def _lower_email(cls, v: str) -> str:
        return v.lower()


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    email: str
    role: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


# ---------- events ----------
class EventCreate(BaseModel):
    code: EventCode
    name: Text100
    venue: Text100
    category: Category
    description: str = Field(default="", max_length=2000)
    image_url: str | None = Field(default=None, max_length=500)
    starts_at: AwareDatetime  # must carry a timezone, so "7 pm" is never ambiguous
    price: Price
    seats_available: StrictInt = Field(ge=0, le=1_000_000)

    _url = field_validator("image_url")(_check_image_url)


class EventUpdate(BaseModel):
    """Partial update: only the fields actually sent are changed. Seats change via add-seats."""
    code: EventCode | None = None
    name: Text100 | None = None
    venue: Text100 | None = None
    category: Category | None = None
    description: str | None = Field(default=None, max_length=2000)
    image_url: str | None = Field(default=None, max_length=500)
    starts_at: AwareDatetime | None = None
    price: Price | None = None

    _url = field_validator("image_url")(_check_image_url)

    @model_validator(mode="after")
    def _validate_sent_fields(self):
        if not self.model_fields_set:
            raise ValueError("No fields to update")
        for field in self.model_fields_set:
            if field != "image_url" and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class AddSeatsIn(BaseModel):
    seats: StrictInt = Field(ge=1, le=1_000_000)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    venue: str
    category: str
    description: str
    image_url: str | None
    starts_at: datetime
    price: Decimal
    total_seats: int
    seats_available: int        # confirmed-booking view
    seats_on_hold: int = 0      # currently reserved by unexpired holds
    seats_bookable: int = 0     # seats_available minus seats_on_hold (what a new buyer can get)


class EventSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    code: str
    name: str
    venue: str
    starts_at: datetime
    image_url: str | None


# ---------- bookings & holds ----------
class BookingCreate(BaseModel):
    # StrictInt rejects 1.5, "2", true and null instead of silently coercing them.
    tickets: StrictInt = Field(ge=1, le=1_000_000)


class HoldCreate(BaseModel):
    quantity: StrictInt = Field(ge=1, le=1_000_000)


class HoldOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    event_id: int
    quantity: int
    expires_at: datetime
    expires_in_seconds: int = 0


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    user_id: int
    event_id: int
    tickets: int
    total_price: Decimal
    booked_at: datetime
    status: str
    cancelled_at: datetime | None
    can_cancel: bool = False
    event: EventSummary