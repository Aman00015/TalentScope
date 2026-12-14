"""Reproducible relevance filters and deduplication."""

import re
from datetime import date

from app.schemas import Employment, HiringRequest, JobPosting, SearchPlan, WorkMode
from app.services.locations import (
    location_levels,
    location_names,
    location_parts,
    location_qualifiers,
)
from app.services.titles import (
    canonical,
    matches_role,
    role_words,
    seniority_in_title,
    title_query_key,
)
from app.services.web_stack import matches_web_stack


def unique_postings(postings: list[JobPosting]) -> list[JobPosting]:
    """Deduplicate provider IDs, source links and equivalent posting fingerprints."""
    seen_ids: dict[tuple[str, str], int] = {}
    seen_urls: dict[str, int] = {}
    seen_fingerprints: dict[tuple[str, ...], int] = {}
    unique = []
    for posting in postings:
        snippet = canonical(posting.description)
        identifier = (posting.provider, posting.id)
        url = str(posting.source_url) if posting.source_url else None
        fingerprint = (
            title_query_key(posting.title),
            canonical(posting.company or ""),
            ", ".join(
                location_names(part)[0]
                for part in (posting.location or "").split(",")
                if part.strip()
            ),
            snippet[:200],
        )
        comparable = len(snippet) >= 80 and all(fingerprint)
        index = seen_ids.get(identifier)
        if index is None and url:
            index = seen_urls.get(url)
        if index is None and comparable:
            index = seen_fingerprints.get(fingerprint)
        if index is None:
            index = len(unique)
            unique.append(posting)
        elif posting.work_modes and not unique[index].work_modes:
            unique[index] = unique[index].model_copy(update={"work_modes": posting.work_modes})
        seen_ids[identifier] = index
        if url:
            seen_urls[url] = index
        if comparable:
            seen_fingerprints[fingerprint] = index
    return unique


def _matches_market(posting: JobPosting, plan: SearchPlan) -> bool:
    if plan.scope == "country":
        return True
    parts = location_parts(plan.location, plan.country)
    if not parts:
        return False
    aliases = location_names(parts[0])
    names = location_levels(list(aliases), plan.country) if plan.scope == "region" else aliases
    qualifiers = location_qualifiers(parts[1:], plan.country)
    for group in posting.location_groups or [[posting.location or "", *posting.location_path]]:
        levels = location_levels(group, plan.country)
        if qualifiers <= levels and any(
            f" {name} " in f" {level} " for name in names for level in levels
        ):
            return True
    return False


def work_mode_match(posting: JobPosting, requested: WorkMode) -> bool | None:
    """Return None when neither a matching nor a different arrangement is documented."""
    if posting.work_modes:
        return requested in posting.work_modes
    raw = f"{posting.title} {posting.description}"
    text = canonical(raw)
    denied = {
        "remote": r"\b(no remote|not remote|remote work is not|remote not)\b",
        "hybrid": r"\b(no hybrid|not hybrid|hybrid work is not)\b",
        "on-site": r"\b(no on site|not on site|no onsite|not onsite)\b",
    }
    if re.search(denied[requested], text):
        return False
    observed = {
        "remote": bool(
            re.search(
                r"\b(?:work(?:ing)? from home|wfh|telecommut(?:e|ing)|fully remote|remote first|"
                r"remote (?:work\w*|role|position|job|option|setup|arrangement)|"
                r"(?:role is|position is|location) remote)\b",
                text,
            )
            or re.search(r"(?:\(|\[)\s*remote\s*(?:\)|\])", raw, re.IGNORECASE)
            or canonical(posting.description) == "remote"
            or re.search(r"\bremote$", canonical(posting.title))
        ),
        "hybrid": bool(
            re.search(
                r"\b(?:hybrid (?:work\w*|role|position|job|schedule|model|setup|arrangement|option|mode)|"
                r"(?:work location|work mode|work arrangement|role is|position is) hybrid)\b",
                text,
            )
            or re.search(r"(?:\(|\[)\s*hybrid\s*(?:\)|\])", raw, re.IGNORECASE)
            or canonical(posting.description) == "hybrid"
            or re.search(r"\bhybrid$", canonical(posting.title))
        ),
        "on-site": bool(re.search(r"\b(on site|onsite|in office)\b", text)),
    }
    # Office days also occur in hybrid ads. Require evidence of a separate on-site option.
    if requested == "on-site" and observed["hybrid"] and not re.search(denied["hybrid"], text):
        return bool(re.search(r"\b(?:fully|entirely) (?:on site|onsite|in office)\b", text))
    if observed[requested]:
        return True
    if any(found and not re.search(denied[mode], text) for mode, found in observed.items()):
        return False
    return None


def _matches_preferences(posting: JobPosting, request: HiringRequest) -> bool:
    title = canonical(posting.title)
    seniority = request.seniority or seniority_in_title(request.role or "")
    if seniority:
        level = canonical(seniority)
        markers = {
            "senior": r"\b(senior|sr|iii)\b",
            "intern": r"\b(intern|internship)\b",
            "internship": r"\b(intern|internship)\b",
            "junior": r"\b(junior|jr|entry level|graduate)\b",
            "entry level": r"\b(junior|jr|entry level|graduate)\b",
            "mid level": r"\b(mid level|intermediate|ii)\b",
        }
        if not re.search(markers.get(level, rf"\b{re.escape(level)}\b"), title):
            return False
    return request.employment is None or employment_match(posting, request.employment) is not False


def employment_match(posting: JobPosting, employment: Employment) -> bool | None:
    contract = (
        posting.contract_time if employment in ("full_time", "part_time") else posting.contract_type
    )
    return contract == employment if contract else None


def relevant_postings(
    postings: list[JobPosting],
    request: HiringRequest,
    plan: SearchPlan,
    retry: int,
    today: date,
) -> list[JobPosting]:
    expected = role_words(request.role or plan.primary_title)
    return [
        job
        for job in postings
        if (job.published is None or 0 <= (today - job.published).days <= plan.days(retry))
        and (
            matches_web_stack(job, request, expected)
            if request.required_technologies
            else matches_role(job.title, expected)
        )
        and _matches_preferences(job, request)
        and (
            _matches_market(job, plan)
            and (request.work_mode is None or work_mode_match(job, request.work_mode) is True)
            or plan.remote_alternative
            and work_mode_match(job, "remote") is True
        )
    ]
