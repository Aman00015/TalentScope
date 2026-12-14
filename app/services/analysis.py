"""Deterministic market statistics from normalized, deduplicated evidence."""

import re
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from statistics import median, quantiles

from app.report import Compensation, Confidence, Demand, Frequency, MarketStatistics, SalaryBand
from app.schemas import JobPosting, PostingSkills, SkillMention, SkillSnippet
from app.services.postings import canonical

SKILL_ALIASES = {
    "postgres": "PostgreSQL",
    "postgresql": "PostgreSQL",
    "react": "React",
    "react.js": "React",
    "reactjs": "React",
    "nodejs": "Node.js",
    "node.js": "Node.js",
    "node js": "Node.js",
    "sql": "SQL",
    "python": "Python",
    "power bi": "Power BI",
    "powerbi": "Power BI",
    "ms excel": "Excel",
    "microsoft excel": "Excel",
    "excel": "Excel",
    "js": "JavaScript",
    "javascript": "JavaScript",
    "ts": "TypeScript",
    "typescript": "TypeScript",
    "aws": "AWS",
    "amazon web services": "AWS",
    "google cloud platform": "Google Cloud",
    "gcp": "Google Cloud",
    "rest api": "REST APIs",
    "rest apis": "REST APIs",
}
PERIOD_FACTORS = {"hourly": 2080, "monthly": 12, "annual": 1}
MIN_BAND_OBSERVATIONS = 5
FALLBACK_TERMS = (
    {alias: name for alias, name in SKILL_ALIASES.items() if alias not in {"js", "ts"}}
    | {
        name.casefold(): name
        for name in (
            "Azure",
            "Basic Life Support",
            "C#",
            "C++",
            "Clinical Documentation",
            "Design Systems",
            "Docker",
            "Electronic Health Records",
            "Figma",
            "Git",
            "Java",
            "Kubernetes",
            "Linux",
            "Medication Administration",
            "Patient Assessment",
            "Patient Care",
            "pandas",
            "Snowflake",
            "Spark",
            "Tableau",
            "Terraform",
            "Usability Testing",
            "Wireframing",
        )
    }
    | {
        "bls": "Basic Life Support",
        "ehr": "Electronic Health Records",
        "visualización de datos": "Data Visualization",
        "data visualization": "Data Visualization",
        "data visualisation": "Data Visualization",
    }
)
NONTECHNICAL_TERMS = {
    name.casefold(): name
    for name in (
        "Project Management",
        "Stakeholder Communication",
        "Team Leadership",
        "Written Communication",
    )
}
FALLBACK_TERM = re.compile(
    r"(?<!\w)(?:"
    + "|".join(
        re.escape(term)
        for term in sorted(FALLBACK_TERMS | NONTECHNICAL_TERMS, key=len, reverse=True)
    )
    + r")(?![\w+#])",
    re.I,
)
SKILL_CONTEXT = re.compile(
    r"\b(?:candidates?|experience|expertise|hands.on|know(?:ledge)?|proficien\w*|requir\w*|"
    r"qualifications?|certificat\w*|skills?|skilled|must|should|duties|responsibilit\w*|"
    r"using|you.ll use|you will use|work(?:ing)? with|experiencia|conocimientos?|"
    r"requisitos?|dominio|habilidades?|certificaci[oó]n)\b",
    re.I,
)
NEGATIVE_CONTEXT = re.compile(
    r"\b(?:no|not|without)\b.{0,75}\b(?:experience|knowledge|required|necessary|needed)\b|"
    r"\b(?:not required|not necessary|not needed|no se requiere|no es necesari[oa])\b",
    re.I,
)


def literal_skills(job: SkillSnippet) -> PostingSkills:
    """Match a limited vocabulary to literal requirements when model extraction fails."""
    skills = {}
    for phrase in re.split(r"(?<=[.!?;])\s+|\n+", job.description):
        if not SKILL_CONTEXT.search(phrase) or NEGATIVE_CONTEXT.search(phrase):
            continue
        for match in FALLBACK_TERM.finditer(phrase):
            quote = match[0]
            if quote in {"excel", "react"}:
                continue
            key = quote.casefold()
            if name := NONTECHNICAL_TERMS.get(key):
                skills.setdefault(name, SkillMention(name=name, kind="nontechnical", quote=quote))
            elif name := FALLBACK_TERMS.get(key):
                skills.setdefault(name, SkillMention(name=name, kind="technical", quote=quote))
    return PostingSkills(posting_id=job.id, skills=list(skills.values())[:12])


def skill_name(name: str) -> str:
    return SKILL_ALIASES.get(_skill_key(name), " ".join(name.split()))


def _skill_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _percent(count: int, total: int) -> float:
    return round(100 * count / total, 1) if total else 0.0


def confidence(count: int, coverage: float, *, consistent: bool = True) -> Confidence:
    """Rate support and completeness separately from claims of population coverage."""
    if count >= 20 and coverage >= 0.60 and consistent:
        return "High"
    if count >= 5 and coverage >= 0.25:
        return "Medium"
    return "Low"


def annual_salary(job: JobPosting, currency: str) -> float | None:
    """Return one annualized, employer-disclosed value in the analysis currency."""
    if (
        job.salary_source != "disclosed"
        or job.currency != currency
        or job.salary_period not in PERIOD_FACTORS
        or (job.salary_period == "hourly" and job.contract_time == "part_time")
    ):
        return None
    if job.salary_min and job.salary_max and job.salary_min > job.salary_max:
        return None
    values = [amount for amount in (job.salary_min, job.salary_max) if amount is not None]
    if not values:
        return None
    # A one-sided bound does not describe the advertised range midpoint.
    if len(values) == 1:
        return None
    return median(values) * PERIOD_FACTORS[job.salary_period]


def compensation(
    postings: list[JobPosting], currency: str
) -> tuple[Compensation, dict[str, float]]:
    with_amount = [
        job for job in postings if job.salary_min is not None or job.salary_max is not None
    ]
    counts = Counter(job.salary_source for job in with_amount)
    values = {
        job.id: value for job in with_amount if (value := annual_salary(job, currency)) is not None
    }
    band = None
    if values:
        quartiles = (
            quantiles(values.values(), n=4, method="inclusive") if len(values) >= 2 else None
        )
        band = SalaryBand(
            currency=currency,
            median=round(median(values.values()), 2),
            p25=round(quartiles[0], 2) if quartiles else None,
            p75=round(quartiles[2], 2) if quartiles else None,
        )
    return Compensation(
        disclosed=counts["disclosed"],
        disclosure_percent=_percent(counts["disclosed"], len(postings)) if postings else None,
        provider_estimated=counts["provider_estimated"],
        unknown_provenance=counts["unknown"],
        excluded_disclosed=counts["disclosed"] - len(values),
        usable=len(values),
        band=band,
        posting_ids=list(values),
    ), values


def _demand(postings: list[JobPosting], today: date) -> Demand:
    months = Counter(job.published.strftime("%Y-%m") for job in postings if job.published)
    groups = defaultdict(list)
    names = {}
    for job in postings:
        if job.company:
            company = canonical(job.company)
            names.setdefault(company, job.company)
            groups[company].append(job.id)
    employers = [
        Frequency(
            name=names[key],
            count=len(ids),
            percent=_percent(len(ids), len(postings)),
            posting_ids=ids,
        )
        for key, ids in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
    ]
    return Demand(
        dated=sum(months.values()),
        recent=sum(0 <= (today - job.published).days < 14 for job in postings if job.published),
        date_distribution=dict(sorted(months.items())),
        employers=employers,
        known_employer=sum(len(ids) for ids in groups.values()),
    )


def _contains_quote(quote: str, text: str) -> bool:
    return re.sub(r"\s+", " ", quote.casefold()) in re.sub(r"\s+", " ", text.casefold())


def skill_frequencies(
    postings: list[JobPosting], extractions: list[PostingSkills]
) -> list[Frequency]:
    source = {job.id: job.description for job in postings}
    groups: dict[str, dict[str, str]] = defaultdict(dict)
    names = {}
    for extraction in extractions:
        if extraction.posting_id not in source:
            continue
        for skill in extraction.skills:
            if not _contains_quote(skill.quote, source[extraction.posting_id]):
                continue
            name = skill_name(skill.name)
            key = _skill_key(name)
            names.setdefault(key, name)
            groups[key].setdefault(extraction.posting_id, skill.kind)
    return [
        Frequency(
            name=names[key],
            count=len(matches),
            percent=_percent(len(matches), len(postings)),
            posting_ids=list(matches),
            kind=Counter(matches.values()).most_common(1)[0][0],
        )
        for key, matches in sorted(groups.items(), key=lambda item: (-len(item[1]), item[0]))
    ]


def aggregate(
    postings: list[JobPosting],
    extractions: list[PostingSkills],
    currency: str,
    today: date,
) -> tuple[MarketStatistics, dict[str, float]]:
    pay, amounts = compensation(postings, currency)
    covered = {row.posting_id for row in extractions}
    return MarketStatistics(
        demand=_demand(postings, today),
        compensation=pay,
        skills=skill_frequencies(postings, extractions),
        skills_coverage=sum(job.id in covered and bool(job.description) for job in postings),
    ), amounts
