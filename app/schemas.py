"""Validated contracts for intake, searches and posting extraction."""

from datetime import date
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    TypeAdapter,
)

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=240)]


def _lower(value: object) -> object:
    return value.lower() if isinstance(value, str) else value


def _upper(value: object) -> object:
    return value.upper() if isinstance(value, str) else value


Country = Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{2}$"), BeforeValidator(_lower)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Za-z]{3}$"), BeforeValidator(_upper)]
_HTTP_URL = TypeAdapter(HttpUrl)


def _web_url(value: str) -> str:
    url = _HTTP_URL.validate_python(value)
    if url.username or url.password:
        raise ValueError("Posting URLs must not contain credentials")
    return str(url)


WebUrl = Annotated[str, AfterValidator(_web_url)]
PayPeriod = Literal["hourly", "monthly", "annual"]
PaySource = Literal["disclosed", "provider_estimated", "unknown"]
Employment = Literal["full_time", "part_time", "permanent", "contract"]
WorkMode = Literal["remote", "hybrid", "on-site"]
WebTechnology = Literal["JavaScript", "Node.js", "React", "TypeScript"]
JobProvider = Literal["adzuna", "theirstack"]
SearchArea = Literal["market", "remote"]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HiringRequest(Schema):
    role: ShortText | None = None
    location: ShortText | None = None
    country: Country | None = None
    scope: Literal["local", "region", "country"] | None = None
    seniority: ShortText | None = None
    employment: Employment | None = None
    work_mode: WorkMode | None = None
    preferred_work_mode: WorkMode | None = None
    remote_alternative: bool = False
    currency: Currency | None = None
    search_days: int | None = Field(default=None, ge=7, le=90)
    requirements: list[ShortText] = Field(default_factory=list, max_length=10)
    required_technologies: list[WebTechnology] = Field(default_factory=list, max_length=4)


class Intake(Schema):
    request: HiringRequest
    questions: list[Question] = Field(default_factory=list, max_length=3)
    assumptions: list[ShortText] = Field(default_factory=list, max_length=5)


class IntakeDraft(Schema):
    request: HiringRequest
    role_question: Question | None = None
    location_question: Question | None = None
    work_mode_question: Question | None = None
    assumptions: list[ShortText] = Field(default_factory=list, max_length=5)


class Clarification(Schema):
    questions: list[Question]
    answers: list[Annotated[str, StringConstraints(strip_whitespace=True, max_length=700)]] = Field(
        min_length=1, max_length=3
    )


class SearchDraft(Schema):
    primary_title: ShortText
    variants: list[ShortText] = Field(default_factory=list, max_length=6)
    max_days: int = Field(ge=7, le=90)
    target: int = Field(ge=1, le=400)
    location: ShortText
    country: Country
    employment: Employment | None = None


class SearchPlan(SearchDraft):
    scope: Literal["local", "region", "country"]
    work_mode: WorkMode | None = None
    remote_alternative: bool = False

    def titles(self, retry: int) -> list[str]:
        count = (3, 5, 7)[retry]
        return list(dict.fromkeys([self.primary_title, *self.variants]))[:count]

    def days(self, retry: int) -> int:
        return self.max_days + (0, 30, 60)[retry]


class PlanEdits(Schema):
    primary_title: ShortText | None = None
    variants: list[ShortText] | None = Field(default=None, max_length=6)
    max_days: int | None = Field(default=None, ge=7, le=90)
    target: int | None = Field(default=None, ge=1, le=400)


class PlanApproval(Schema):
    original: SearchPlan
    approved: SearchPlan
    modifications: list[str]


class SkillSnippet(Schema):
    id: ShortText
    description: str = ""


class JobPosting(SkillSnippet):
    provider: JobProvider = "adzuna"
    title: ShortText
    company: str | None = None
    location: str | None = None
    location_path: list[str] = Field(default_factory=list)
    location_groups: list[list[str]] = Field(default_factory=list)
    published: date | None = None
    salary_min: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    salary_max: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    currency: Currency | None = None
    salary_period: PayPeriod | None = None
    salary_source: PaySource = "unknown"
    source_url: WebUrl | None = None
    contract_time: str | None = None
    contract_type: str | None = None
    work_modes: list[WorkMode] = Field(default_factory=list)


class SkillMention(Schema):
    name: ShortText
    kind: Literal["technical", "nontechnical"]
    quote: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class PostingSkills(Schema):
    posting_id: ShortText
    skills: list[SkillMention] = Field(max_length=12)


class SkillBatch(Schema):
    postings: list[PostingSkills]


class SearchEvent(TypedDict):
    provider: NotRequired[JobProvider]
    area: NotRequired[SearchArea]
    title: str
    page: int
    days: int
    reported_count: int | None
    returned: int
    normalized: int
    has_more: bool
    error: str | None
