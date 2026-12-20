import calendar
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from typing import Annotated, Optional, Literal, Union
from datetime import datetime

from .events_logic import MAX_INTERVAL


# Auth
class UserRegister(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserLogin(BaseModel):
    username: str
    password: str
    remember: bool = False


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value or any(ord(char) < 32 for char in value):
            raise ValueError("Enter a name without control characters")
        return value


class ApiKeyOut(BaseModel):
    id: str
    name: str
    key: str


class TwoFactorRequired(BaseModel):
    requires_2fa: Literal[True] = True


class UserOut(BaseModel):
    id: int
    username: str
    email: str
    is_admin: bool
    has_password: bool
    language: str
    created_at: datetime

    model_config = {"from_attributes": True}


class LanguageUpdate(BaseModel):
    language: Literal["en", "de", "es", "fr", "it", "pt-PT"]


class ChangePassword(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


class AccountDelete(BaseModel):
    # Only required for accounts that have a local password; an OIDC-only
    # account has nothing to check it against.
    password: Optional[str] = None


class RegistrationStatusOut(BaseModel):
    enabled: bool


class PasswordResetStatusOut(BaseModel):
    enabled: bool


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(min_length=8, max_length=128)


# OIDC
class OidcConfigOut(BaseModel):
    enabled: bool
    provider_name: str
    disable_password_login: bool


class OidcAuthorizeOut(BaseModel):
    auth_url: str
    state: str


class OidcExchangeRequest(BaseModel):
    code: str


# Admin
class UserAdminUpdate(BaseModel):
    is_admin: Optional[bool] = None


# Notifications
class NotificationChannelOut(BaseModel):
    channel: str
    enabled: bool
    config: dict


NOTIFY_TIME_PATTERN = r"^([01]\d|2[0-3]):[0-5]\d$"  # 24h "HH:MM"


class NotifyPreferencesOut(BaseModel):
    notify_time: str


class NotifyPreferencesUpdate(BaseModel):
    notify_time: str = Field(pattern=NOTIFY_TIME_PATTERN)


class NotificationChannelUpdate(BaseModel):
    enabled: bool
    config: dict = {}


class PushSubscriptionKeys(BaseModel):
    p256dh: str
    auth: str


class PushSubscriptionCreate(BaseModel):
    endpoint: str
    keys: PushSubscriptionKeys


class PushSubscriptionDelete(BaseModel):
    endpoint: str


class VapidPublicKeyOut(BaseModel):
    public_key: Optional[str]


# Events
class EventTypeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    interval: int = Field(default=1, ge=1, le=MAX_INTERVAL)
    unit: Literal["day", "week", "month", "year"] = "year"


class EventTypeUpdate(BaseModel):
    """Fields left out keep their current value, so a rename doesn't reset
    the cadence."""

    name: str = Field(min_length=1, max_length=64)
    interval: Optional[int] = Field(default=None, ge=1, le=MAX_INTERVAL)
    unit: Optional[Literal["day", "week", "month", "year"]] = None


class EventTypeOut(BaseModel):
    id: int
    name: str
    is_default: bool
    interval: int
    unit: str

    model_config = {"from_attributes": True}


class EventTypeReorder(BaseModel):
    ids: list[int]


class EventInput(BaseModel):
    event_type_id: int
    month: int = Field(ge=1, le=12)
    day: int = Field(ge=1, le=31)
    year: Optional[int] = Field(default=None, ge=1, le=2100)
    year_known: bool = True
    notes: Optional[str] = Field(default=None, max_length=10000)
    notify: bool = True

    @model_validator(mode="after")
    def _validate_date(self):
        if not self.year_known:
            self.year = None
        # A reference (leap) year when the year is unknown, so Feb 29 is
        # still accepted rather than rejected for lack of a concrete year.
        reference_year = self.year if self.year else 2000
        max_day = calendar.monthrange(reference_year, self.month)[1]
        if self.day > max_day:
            raise ValueError(f"{self.month}/{self.day} is not a valid date")
        return self


class EventOut(BaseModel):
    id: int
    event_type: EventTypeOut
    month: int
    day: int
    year: Optional[int]
    year_known: bool
    notes: Optional[str]
    notify: bool
    days_until: int
    days_since: int

    model_config = {"from_attributes": True}


def _clean_address(value: Optional[str]) -> Optional[str]:
    value = value.strip() if value else None
    return value or None


class PersonCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    address: Optional[str] = Field(default=None, max_length=500)
    event: EventInput

    _strip_address = field_validator("address")(_clean_address)


class ExistingEventInput(EventInput):
    id: int


class PersonUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    # Left out of the request means unchanged; null or blank clears it.
    address: Optional[str] = Field(default=None, max_length=500)
    events: Optional[list[ExistingEventInput]] = None

    _strip_address = field_validator("address")(_clean_address)


class CardEventInput(EventInput):
    id: Optional[int] = Field(default=None, ge=1)


class CardSave(BaseModel):
    """Complete card contents, including added and removed dates."""
    name: str = Field(min_length=1, max_length=100)
    address: Optional[str] = Field(default=None, max_length=500)
    events: list[CardEventInput] = Field(min_length=1, max_length=5000)

    _strip_address = field_validator("address")(_clean_address)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Name must not be blank")
        return value


class PersonOut(BaseModel):
    id: int
    name: str
    address: Optional[str] = None
    image_url: Optional[str]
    # "carddav" for a card kept in sync with an address book, else null.
    source: Optional[str] = None
    events: list[EventOut]

    model_config = {"from_attributes": True}


class ImageUrlRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2000)


# Bulk actions on cards
BulkIds = Annotated[list[int], Field(min_length=1, max_length=5000)]


class BulkDelete(BaseModel):
    action: Literal["delete"]
    ids: BulkIds


class BulkSetType(BaseModel):
    """Changes dates of one type to another on the chosen cards. It swaps a
    specific type rather than assigning one, so a card holding both a
    Birthday and an Anniversary keeps them apart."""

    action: Literal["set_type"]
    ids: BulkIds
    from_event_type_id: int
    to_event_type_id: int


class BulkSetNotify(BaseModel):
    action: Literal["set_notify"]
    ids: BulkIds
    notify: bool


BulkRequest = Annotated[Union[BulkDelete, BulkSetType, BulkSetNotify], Field(discriminator="action")]


class BulkResult(BaseModel):
    people: int
    dates: int


# CardDAV
class CardDavSave(BaseModel):
    url: str = Field(min_length=1, max_length=2000)
    username: str = Field(default="", max_length=200)
    # Left out (or null) keeps the saved password.
    password: Optional[str] = Field(default=None, max_length=500)


class CardDavOut(BaseModel):
    url: str
    username: str
    has_password: bool
    last_attempt_at: Optional[datetime]
    last_sync_at: Optional[datetime]
    last_error: Optional[str]
    last_result: Optional[dict]


# Card sharing between users
class ShareCardRequest(BaseModel):
    email: EmailStr


class CardShareEventOut(BaseModel):
    type_name: str
    interval: int
    unit: str
    month: int
    day: int
    year: Optional[int] = None
    year_known: bool
    notes: Optional[str] = None
    notify: bool


class CardShareOut(BaseModel):
    id: int
    sender_username: str
    name: str
    address: Optional[str] = None
    image_url: Optional[str] = None
    events: list[CardShareEventOut]
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class CardShareCount(BaseModel):
    count: int
