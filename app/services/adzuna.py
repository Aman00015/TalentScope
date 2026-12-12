"""Read-only Adzuna client and defensive normalization of API records."""

import logging
import math
import re
from dataclasses import dataclass
from datetime import date
from html import unescape
from time import sleep
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

import httpx
from pydantic import TypeAdapter, ValidationError

from app.config import Settings
from app.schemas import Currency, JobPosting, PayPeriod, SearchPlan, WebUrl

logger = logging.getLogger(__name__)
BASE_URL = "https://api.adzuna.com/v1/api"
MARKETS = dict(
    gb="GBP",
    us="USD",
    at="EUR",
    au="AUD",
    be="EUR",
    br="BRL",
    ca="CAD",
    ch="CHF",
    de="EUR",
    es="EUR",
    fr="EUR",
    in_="INR",
    it="EUR",
    mx="MXN",
    nl="EUR",
    nz="NZD",
    pl="PLN",
    sg="SGD",
    za="ZAR",
)
MARKETS["in"] = MARKETS.pop("in_")
URL = TypeAdapter(WebUrl)
CURRENCY = TypeAdapter(Currency)
PERIOD_PATTERNS = (
    ("hourly", r"\b(?:per hour|an hour|hourly)\b|/\s*(?:hr|hour)\b"),
    ("monthly", r"\b(?:per month|a month|monthly)\b|/\s*(?:mo|month)\b"),
    (
        "annual",
        r"\b(?:per year|per annum|annually|annual salary|salary annually)\b|/\s*(?:yr|year)\b",
    ),
)


class JobsFailure(RuntimeError):
    """A safe, credential-free error from the jobs provider."""

    def __init__(self, message: str, *, stop_search: bool = False) -> None:
        super().__init__(message)
        self.stop_search = stop_search


@dataclass(frozen=True)
class JobPage:
    count: int | None
    raw_count: int
    postings: list[JobPosting]
    has_more: bool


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


def period_from(
    data: dict, description: str, low: float | None, high: float | None
) -> PayPeriod | None:
    """Use an explicit period or an amount adjacent to a pay-period phrase."""
    aliases = {
        "hour": "hourly",
        "hourly": "hourly",
        "month": "monthly",
        "monthly": "monthly",
        "year": "annual",
        "yearly": "annual",
        "annual": "annual",
    }
    explicit = clean_text(data.get("salary_period")).casefold()
    if explicit:
        return aliases.get(explicit)
    periods = set()
    for period, pattern in PERIOD_PATTERNS:
        for match in re.finditer(pattern, description, re.IGNORECASE):
            nearby = description[max(0, match.start() - 35) : match.start()]
            values = re.findall(r"(\d[\d,]*(?:\.\d+)?)\s*([kK]?)", nearby)
            for digits, thousands in values:
                parsed = float(digits.replace(",", "")) * (1000 if thousands else 1)
                if parsed in (low, high):
                    periods.add(period)
    return periods.pop() if len(periods) == 1 else None


def normalize(record: Any, country: str, private_tokens: tuple[str, ...] = ()) -> JobPosting | None:
    if not isinstance(record, dict):
        return None
    identifier, title = record.get("id"), clean_text(record.get("title"))
    if not isinstance(identifier, (int, str)) or not str(identifier).strip() or not title:
        return None
    location = record.get("location")
    location = location if isinstance(location, dict) else {}
    areas = location.get("area")
    areas = (
        [clean_text(area) for area in areas if clean_text(area)] if isinstance(areas, list) else []
    )
    company = record.get("company")
    description = clean_text(record.get("description"))[:4000]
    try:
        published = date.fromisoformat(str(record.get("created", ""))[:10])
    except ValueError:
        published = None
    low, high = amount(record.get("salary_min")), amount(record.get("salary_max"))
    provenance = {"0": "disclosed", "1": "provider_estimated"}.get(
        str(record.get("salary_is_predicted")), "unknown"
    )
    currency = None
    if low or high:
        try:
            currency = CURRENCY.validate_python(record.get("salary_currency") or MARKETS[country])
        except ValidationError:
            pass
    period = period_from(record, description, low, high) if low or high else None
    try:
        return JobPosting(
            id=str(identifier),
            title=title[:140],
            company=clean_text(company.get("display_name")) or None
            if isinstance(company, dict)
            else None,
            location=clean_text(location.get("display_name")) or None,
            location_path=areas,
            description=description,
            published=published,
            salary_min=low,
            salary_max=high,
            currency=currency,
            salary_period=period,
            salary_source=provenance,
            source_url=source_link(record.get("redirect_url"), private_tokens),
            contract_time=clean_text(record.get("contract_time")) or None,
            contract_type=clean_text(record.get("contract_type")) or None,
        )
    except ValidationError:
        return None


class Adzuna:
    def __init__(self, settings: Settings, client: httpx.Client) -> None:
        self.settings = settings
        self.client = client

    def search(self, plan: SearchPlan, title: str, page: int) -> JobPage:
        if not self.settings.jobs_configured:
            raise JobsFailure("Add the Adzuna app ID and key before searching.", stop_search=True)
        if plan.country not in MARKETS:
            raise JobsFailure("Adzuna does not support the requested country.", stop_search=True)
        # Apply publication windows locally. This also checks records when a provider ignores
        # the documented max_days filter or rejects it for a particular market.
        params = {
            "app_id": self.settings.adzuna_app_id.get_secret_value(),
            "app_key": self.settings.adzuna_app_key.get_secret_value(),
            "what": title,
            "results_per_page": self.settings.jobs_page_size,
        }
        if plan.scope != "country":
            params["where"] = plan.location
        if plan.employment:
            params[plan.employment] = 1
        response = self._get(plan.country, page, params)
        try:
            data = response.json()
            records = data["results"]
            if not isinstance(records, list):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise JobsFailure("Adzuna returned an unreadable job response.") from None
        count = data.get("count")
        count = count if type(count) is int and count >= 0 else None
        tokens = (params["app_id"], params["app_key"])
        postings = [
            job for row in records if (job := normalize(row, plan.country, tokens)) is not None
        ]
        has_more = len(records) >= self.settings.jobs_page_size and (
            count is None or page * self.settings.jobs_page_size < count
        )
        return JobPage(count, len(records), postings, has_more)

    def _get(self, country: str, page: int, params: dict) -> httpx.Response:
        for attempt in range(self.settings.jobs_attempts):
            delay = 0.5 * 2**attempt
            try:
                response = self.client.get(
                    f"{BASE_URL}/jobs/{country}/search/{page}",
                    params=params,
                    headers={"Accept": "application/json"},
                    timeout=self.settings.jobs_timeout,
                )
                status = response.status_code
                logger.info("Adzuna search country=%s page=%d status=%d", country, page, status)
                if response.is_success:
                    return response
                if status in (401, 403, 410):
                    raise JobsFailure(
                        "Adzuna rejected the configured credentials.", stop_search=True
                    )
                if status == 429:
                    problem = "Adzuna rate limit reached. Try again later."
                elif status >= 500:
                    problem = "Adzuna is temporarily unavailable."
                else:
                    raise JobsFailure(f"Adzuna rejected a search (HTTP {status}).")
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    if int(retry_after) > 5:
                        raise JobsFailure(problem, stop_search=True)
                    delay = max(delay, int(retry_after))
            except httpx.TimeoutException:
                problem = "Adzuna timed out."
            except httpx.RequestError:
                problem = "Adzuna could not be reached."
            if attempt + 1 < self.settings.jobs_attempts:
                sleep(delay)
        raise JobsFailure(problem, stop_search="rate limit" in problem)
