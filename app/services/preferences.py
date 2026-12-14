"""Opt-in hiring defaults in a profile-scoped LangGraph Store."""

import re
from contextlib import contextmanager
from pathlib import Path

from langgraph.store.base import BaseStore
from langgraph.store.sqlite import SqliteStore
from pydantic import Field, field_validator

from app.schemas import Currency, Employment, HiringRequest, Schema, ShortText, WorkMode
from app.services.adzuna import MARKETS
from app.services.intake import parse_location
from app.services.titles import canonical

_KEY = "hiring_preferences"


class Preferences(Schema):
    currency: Currency | None = None
    employment: Employment | None = None
    work_mode: WorkMode | None = None
    markets: list[ShortText] = Field(default_factory=list, max_length=5)
    search_days: int | None = Field(default=None, ge=7, le=90)

    @field_validator("markets")
    @classmethod
    def validate_markets(cls, markets: list[str]) -> list[str]:
        normalized = []
        for market in markets:
            place = parse_location(market)
            if not place or place[1] not in MARKETS:
                raise ValueError("Use a supported city, a city with its country, or a country.")
            if place[0] not in normalized:
                normalized.append(place[0])
        return normalized


@contextmanager
def open_store(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with SqliteStore.from_conn_string(str(path)) as store:
        store.setup()
        yield store


def read_preferences(store: BaseStore, profile_id: str) -> Preferences:
    item = store.get(("profiles", profile_id), _KEY)
    return Preferences.model_validate(item.value) if item else Preferences()


def save_preferences(store: BaseStore, profile_id: str, preferences: Preferences) -> None:
    if preferences == Preferences():
        store.delete(("profiles", profile_id), _KEY)
    else:
        store.put(("profiles", profile_id), _KEY, preferences.model_dump(mode="json"))


def apply_preferences(
    request: HiringRequest,
    preferences: Preferences,
    user_texts: list[str],
    *,
    market_unspecified: bool,
    work_mode_unspecified: bool,
) -> tuple[HiringRequest, list[str], Employment | None]:
    """Apply defaults only after interpreting the current request without memory."""
    text = canonical(" ".join(user_texts))
    changes = {}
    notes = []
    if not request.currency and preferences.currency and "local currency" not in text:
        changes["currency"] = preferences.currency
        notes.append(f"Saved currency {preferences.currency} sets salary reporting.")
    preferred_employment = None
    if (
        not request.employment
        and preferences.employment
        and not re.search(r"\b(?:any employment|any contract|intern(?:ship)?)\b", text)
    ):
        preferred_employment = preferences.employment
        notes.append(
            f"Saved {preferred_employment.replace('_', '-')} employment affects posting order."
        )
    if (
        work_mode_unspecified
        and preferences.work_mode
        and not (request.work_mode or request.preferred_work_mode or request.remote_alternative)
        and not re.search(r"\b(?:any work|any arrangement|flexible on work)\b", text)
    ):
        changes["preferred_work_mode"] = preferences.work_mode
        notes.append(f"Saved {preferences.work_mode} work arrangement affects posting order.")
    if market_unspecified and preferences.markets:
        location, country, scope = parse_location(preferences.markets[0])
        changes.update(location=location, country=country, scope=scope)
        notes.append(f"Saved market {location} fills the unspecified search location.")
    if not request.search_days and preferences.search_days:
        changes["search_days"] = preferences.search_days
        notes.append(f"Saved {preferences.search_days}-day window sets the initial search range.")
    return request.model_copy(update=changes), notes, preferred_employment
