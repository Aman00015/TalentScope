"""Shared contracts and normalization for job search providers."""

import math
import re
from dataclasses import dataclass
from html import unescape
from typing import Any, Protocol
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from pydantic import TypeAdapter, ValidationError

from app.schemas import JobPosting, JobProvider, SearchPlan, WebUrl

JOB_PROVIDERS: dict[JobProvider, tuple[str, str]] = {
    "adzuna": ("The Adzuna API", "https://www.adzuna.co.uk/"),
    "theirstack": ("TheirStack", "https://theirstack.com/"),
}
URL = TypeAdapter(WebUrl)


class JobsFailure(RuntimeError):
    """A safe, credential-free error from a job provider."""

    def __init__(self, message: str, *, stop_search: bool = False) -> None:
        super().__init__(message)
        self.stop_search = stop_search


@dataclass(frozen=True)
class JobPage:
    count: int | None
    raw_count: int
    postings: list[JobPosting]
    has_more: bool


class JobSource(Protocol):
    def search(
        self, plan: SearchPlan, title: str, page: int, *, days: int | None = None
    ) -> JobPage: ...


def clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(unescape(re.sub(r"</?[a-zA-Z][^>]*>", " ", value)).split())


def amount(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value > 0 else None


def source_link(value: Any, private_tokens: tuple[str, ...] = ()) -> str | None:
    try:
        link = URL.validate_python(value)
    except ValidationError:
        return None
    parts = urlsplit(link)
    tokens = tuple(token for token in private_tokens if token)

    def contains_token(text: str) -> bool:
        return any(token in unquote(text) for token in tokens)

    if any(contains_token(part) for part in (parts.netloc, parts.path, parts.fragment)):
        return None
    params = parse_qsl(parts.query, keep_blank_values=True)
    safe = [
        (key, value)
        for key, value in params
        if key.casefold() not in {"app_id", "app_key"}
        and not (contains_token(key) or contains_token(value))
    ]
    return urlunsplit(parts._replace(query=urlencode(safe))) if safe != params else link
