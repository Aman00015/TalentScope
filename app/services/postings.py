"""Reproducible relevance filters and deduplication."""

import re
import unicodedata
from datetime import date

from app.schemas import HiringRequest, JobPosting, SearchPlan


def canonical(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text.casefold())))


def unique_postings(postings: list[JobPosting]) -> list[JobPosting]:
    """Keep one record per source ID or matching title, employer, location and snippet."""
    seen_ids = set()
    seen_fingerprints = set()
    unique = []
    for posting in postings:
        snippet = canonical(posting.description)
        fingerprint = (
            canonical(posting.title),
            canonical(posting.company or ""),
            canonical(posting.location or ""),
            snippet[:200],
        )
        comparable = len(snippet) >= 80 and all(fingerprint)
        duplicate = posting.id in seen_ids or (comparable and fingerprint in seen_fingerprints)
        seen_ids.add(posting.id)
        if comparable:
            seen_fingerprints.add(fingerprint)
        if not duplicate:
            unique.append(posting)
    return unique


def _matches_title(title: str, variants: list[str]) -> bool:
    # Seniority can be a modifier in the confirmed title or a separate intake field.
    modifiers = {
        "senior",
        "sr",
        "junior",
        "jr",
        "mid",
        "level",
        "staff",
        "principal",
        "lead",
        "entry",
    }
    words = set(canonical(title).split())
    for variant in variants:
        expected = set(canonical(variant).split()) - modifiers
        if expected and expected <= words:
            return True
    return False


def _matches_market(posting: JobPosting, plan: SearchPlan) -> bool:
    if plan.scope == "country":
        return True
    place = canonical(plan.location.split(",")[0])
    areas = " " + canonical(" ".join([posting.location or "", *posting.location_path])) + " "
    aliases = {
        "bangalore": ("bangalore", "bengaluru"),
        "bengaluru": ("bangalore", "bengaluru"),
        "bombay": ("bombay", "mumbai"),
        "mumbai": ("bombay", "mumbai"),
    }
    return any(f" {name} " in areas for name in aliases.get(place, (place,)))


def _matches_preferences(posting: JobPosting, request: HiringRequest) -> bool:
    title = canonical(posting.title)
    text = canonical(f"{posting.title} {posting.description}")
    if request.seniority:
        level = canonical(request.seniority)
        markers = {
            "senior": r"\b(senior|sr|iii)\b",
            "junior": r"\b(junior|jr|entry level|graduate)\b",
            "entry level": r"\b(junior|jr|entry level|graduate)\b",
            "mid level": r"\b(mid level|intermediate|ii)\b",
        }
        if not re.search(markers.get(level, rf"\b{re.escape(level)}\b"), title):
            return False
    if request.work_mode:
        patterns = {
            "remote": r"\b(remote|work from home|wfh)\b",
            "hybrid": r"\bhybrid\b",
            "on-site": r"\b(on site|onsite|in office)\b",
        }
        if not re.search(patterns[request.work_mode], text):
            return False
        if request.work_mode == "remote" and re.search(
            r"\b(no remote|not remote|remote work is not|remote not)\b", text
        ):
            return False
    contract = (
        posting.contract_time
        if request.employment in ("full_time", "part_time")
        else posting.contract_type
    )
    return not request.employment or not contract or contract == request.employment


def relevant_postings(
    postings: list[JobPosting],
    request: HiringRequest,
    plan: SearchPlan,
    retry: int,
    today: date,
) -> list[JobPosting]:
    return [
        job
        for job in postings
        if (job.published is None or 0 <= (today - job.published).days <= plan.days(retry))
        and _matches_market(job, plan)
        and _matches_title(job.title, plan.titles(retry))
        and _matches_preferences(job, request)
    ]
