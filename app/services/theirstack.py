"""Read-only TheirStack job search and location lookup."""

import logging
import re
from datetime import date
from functools import lru_cache
from time import sleep
from typing import Any

import httpx
from pydantic import ValidationError

from app.config import Settings
from app.schemas import JobPosting, SearchPlan, WorkMode
from app.services.jobs import JobPage, JobsFailure, amount, clean_text, source_link
from app.services.locations import (
    location_levels,
    location_names,
    location_parts,
    location_qualifiers,
)
from app.services.titles import canonical

logger = logging.getLogger(__name__)
BASE_URL = "https://api.theirstack.com"
WORK_MODES: dict[str, WorkMode] = {"hybrid": "hybrid", "remote": "remote", "on_site": "on-site"}
MAX_PAGE = 5


def _work_modes(record: dict) -> list[WorkMode]:
    types = record.get("workplace_types")
    if isinstance(types, list) and (
        modes := [mode for key, mode in WORK_MODES.items() if key in types]
    ):
        return modes
    flags = [mode for key, mode in WORK_MODES.items() if record.get(key) is True]
    if not flags and record.get("hybrid") is False and record.get("remote") is False:
        return ["on-site"]
    return flags


def normalize(record: Any, country: str, key: str = "") -> JobPosting | None:
    if not isinstance(record, dict):
        return None
    identifier, title = record.get("id"), clean_text(record.get("job_title"))
    if type(identifier) not in (int, str) or not str(identifier).strip() or not title:
        return None
    locations = record.get("locations")
    locations = (
        [
            row
            for row in locations
            if isinstance(row, dict)
            and clean_text(row.get("country_code")).casefold() == country.casefold()
        ]
        if isinstance(locations, list)
        else []
    )
    location = clean_text(locations[0].get("display_name")) if locations else ""
    groups = [
        [
            text
            for field in ("name", "display_name", "admin1_name", "state", "country_name")
            if (text := clean_text(row.get(field)))
        ]
        for row in locations
    ]
    try:
        published = date.fromisoformat(str(record.get("date_posted", ""))[:10])
    except ValueError:
        published = None
    employment = record.get("employment_statuses")
    employment = employment if isinstance(employment, list) else []
    currency = clean_text(record.get("salary_currency")).upper()
    period = {"hour": "hourly", "month": "monthly", "year": "annual"}.get(
        clean_text(record.get("salary_period"))
    )
    try:
        return JobPosting(
            id=f"theirstack:{identifier}",
            provider="theirstack",
            title=title[:140],
            company=clean_text(record.get("company")) or None,
            location=location or clean_text(record.get("location")) or None,
            location_path=list(dict.fromkeys(part for group in groups for part in group)),
            location_groups=[group for group in groups if group],
            description=clean_text(record.get("description"))[:4000],
            published=published,
            salary_min=amount(record.get("min_salary")),
            salary_max=amount(record.get("max_salary")),
            currency=currency if re.fullmatch(r"[A-Z]{3}", currency) else None,
            salary_period=period,
            source_url=next(
                (
                    link
                    for field in ("final_url", "source_url", "url")
                    if (link := source_link(record.get(field), (key,))) is not None
                ),
                None,
            ),
            contract_time=next(
                (status for status in ("full_time", "part_time") if status in employment), None
            ),
            contract_type=next(
                (
                    status
                    for status in ("contract", "temporary", "internship")
                    if status in employment
                ),
                None,
            ),
            work_modes=_work_modes(record),
        )
    except ValidationError:
        return None


class TheirStack:
    def __init__(self, settings: Settings, client: httpx.Client) -> None:
        self.settings = settings
        self.client = client
        self._location_id = lru_cache(maxsize=128)(self._lookup_location)

    def search(
        self, plan: SearchPlan, title: str, page: int, *, days: int | None = None
    ) -> JobPage:
        if not self.settings.theirstack_configured:
            raise JobsFailure("Add a TheirStack API key before searching.", stop_search=True)
        if not 1 <= page <= MAX_PAGE:
            raise JobsFailure(f"TheirStack supports pages 1–{MAX_PAGE} in TalentScope.")
        limit = min(25, self.settings.jobs_page_size, plan.target)
        query = {
            "job_title_or": [" ".join(title.replace(",", " ").split())],
            "job_country_code_or": [plan.country.upper()],
            "posted_at_max_age_days": days if days is not None else plan.max_days,
            "include_total_results": page == 1,
            "limit": limit,
            "page": page - 1,
        }
        if plan.scope != "country":
            query["job_location_or"] = [
                {"id": self._location_id(plan.location, plan.country, plan.scope)}
            ]
        if plan.work_mode:
            query["workplace_types_or"] = [
                "on_site" if plan.work_mode == "on-site" else plan.work_mode
            ]
        if plan.employment in ("full_time", "part_time", "contract"):
            query["employment_statuses_or"] = [plan.employment]
        data = self._request("POST", "/v1/jobs/search", json=query)
        if not isinstance(data, dict) or not isinstance(records := data.get("data"), list):
            raise JobsFailure("TheirStack returned an unreadable job response.")
        metadata = data.get("metadata")
        count = metadata.get("total_results") if page == 1 and isinstance(metadata, dict) else None
        count = count if type(count) is int and count >= 0 else None
        key = self.settings.theirstack_api_key.get_secret_value()
        postings = [
            job for row in records if (job := normalize(row, plan.country, key)) is not None
        ]
        has_more = (
            page < MAX_PAGE and len(records) >= limit and (count is None or page * limit < count)
        )
        return JobPage(count, len(records), postings, has_more)

    def _lookup_location(self, location: str, country: str, scope: str) -> int:
        parts = location_parts(location, country)
        names = location_names(parts[0]) if parts else ()
        hints = location_qualifiers(parts[1:], country)
        feature_prefix = "PPL" if scope == "local" else "ADM"
        for name in names:
            rows = self._request(
                "GET",
                "/v0/catalog/locations",
                params={"name": name, "country_code": country.upper(), "limit": 25},
            )
            if not isinstance(rows, list):
                raise JobsFailure("TheirStack returned an unreadable location lookup.")
            scored = []
            for row in rows:
                if not isinstance(row, dict) or type(row.get("id")) is not int:
                    continue
                code = clean_text(row.get("feature_code"))
                if (
                    canonical(clean_text(row.get("name"))) not in names
                    or clean_text(row.get("country_code")).casefold() != country.casefold()
                    or not code.startswith(feature_prefix)
                ):
                    continue
                levels = location_levels(
                    [clean_text(row.get(field)) for field in ("display_name", "admin1_name")],
                    country,
                )
                if hints <= levels:
                    scored.append((code in {"PPLC", "PPLA", "ADM1"}, row["id"]))
            if scored:
                best_score = max(score for score, _ in scored)
                best_ids = {identifier for score, identifier in scored if score == best_score}
                if len(best_ids) == 1:
                    return best_ids.pop()
        raise JobsFailure("TheirStack could not resolve the confirmed location.", stop_search=True)

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        key = self.settings.theirstack_api_key.get_secret_value()
        for attempt in range(self.settings.jobs_attempts):
            delay = 0.5 * 2**attempt
            try:
                response = self.client.request(
                    method,
                    f"{BASE_URL}{path}",
                    headers={"Authorization": f"Bearer {key}"},
                    timeout=self.settings.jobs_timeout,
                    follow_redirects=False,
                    **kwargs,
                )
            except (httpx.ReadTimeout, httpx.WriteTimeout):
                raise JobsFailure("TheirStack timed out.", stop_search=True) from None
            except httpx.RequestError:
                problem = "TheirStack could not be reached."
            else:
                status = response.status_code
                logger.info("TheirStack %s %s status=%d", method, path, status)
                if response.is_success:
                    try:
                        return response.json()
                    except ValueError:
                        raise JobsFailure("TheirStack returned unreadable data.") from None
                if status in (401, 403):
                    raise JobsFailure("TheirStack rejected the configured key.", stop_search=True)
                if status == 402:
                    raise JobsFailure("TheirStack has insufficient API credits.", stop_search=True)
                if status != 429 and status < 500:
                    raise JobsFailure(f"TheirStack rejected a request (HTTP {status}).")
                problem = (
                    "TheirStack rate limit reached."
                    if status == 429
                    else "TheirStack is temporarily unavailable."
                )
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    delay = max(delay, int(retry_after))
                    if delay > 5:
                        break
            if attempt + 1 < self.settings.jobs_attempts:
                sleep(delay)
        raise JobsFailure(problem, stop_search=True)
