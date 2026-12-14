"""Recognize a React and Node.js hiring stack independently of its job title."""

import re

from app.schemas import HiringRequest, JobPosting, WebTechnology
from app.services.titles import OTHER_OCCUPATIONS, matches_role, role_words

TECHNOLOGIES: dict[str, WebTechnology] = {
    "javascript": "JavaScript",
    "node": "Node.js",
    "react": "React",
    "typescript": "TypeScript",
}
STACK_TERMS = re.compile(
    r"(?<![\w.])(?:(?P<javascript>java[ -]?script|js)|(?P<node>node[.\s-]*js)|"
    r"(?P<react>react(?:[.\s-]*js)?(?![.\s-]+native\b|\s+to\b))|"
    r"(?P<typescript>type[ -]?script))(?!\w)",
    re.IGNORECASE,
)
REACT_AND_NODE = {"React", "Node.js"}
FULL_STACK_ROLE = {"fullstack", "engineer"}
GENERIC_DEVELOPER_ROLES = (
    {"developer"},
    {"engineer"},
    {"software", "engineer"},
    {"web", "developer"},
)
OPTIONAL_OR_ALTERNATIVE = re.compile(
    r"\b(?:optional|preferred|prefer|nice to have|bonus|or|without|no|not)\b", re.I
)
OTHER_STACKS = {
    "java",
    "csharp",
    "cplusplus",
    "dotnet",
    "python",
    "ruby",
    "php",
    "angular",
    "vue",
    "mean",
    "mobile",
}


def technology_mentions(text: str) -> set[WebTechnology]:
    return {TECHNOLOGIES[term.lastgroup] for term in STACK_TERMS.finditer(text)}


def confirmed_web_stack(request: HiringRequest, user_texts: list[str]) -> HiringRequest:
    """Keep only supported, user-supplied technology requirements."""
    mentioned = set().union(*(technology_mentions(text) for text in user_texts))
    required = set(request.required_technologies) & mentioned
    for text in user_texts:
        terms = technology_mentions(text)
        if REACT_AND_NODE <= terms and not OPTIONAL_OR_ALTERNATIVE.search(text):
            required.update(terms)
    role = request.role
    if not REACT_AND_NODE <= required:
        return request.model_copy(update={"required_technologies": []})
    core_role = role_words(STACK_TERMS.sub(" ", role or "")) - {"and", "with", "using"}
    if core_role in GENERIC_DEVELOPER_ROLES or core_role == FULL_STACK_ROLE:
        role = "Full Stack Developer"
    return request.model_copy(
        update={
            "role": role,
            "required_technologies": [t for t in TECHNOLOGIES.values() if t in required],
        }
    )


def web_stack_queries(request: HiringRequest) -> tuple[str, ...]:
    if request.required_technologies and role_words(request.role or "") == FULL_STACK_ROLE:
        return ("Full Stack Developer React Node", "MERN Stack Developer", "Full Stack Engineer")
    return ()


def matches_web_stack(posting: JobPosting, request: HiringRequest, expected: set[str]) -> bool:
    """Require evidence for the stack and preserve incompatible role boundaries."""
    words = role_words(posting.title)
    title_terms = technology_mentions(posting.title)
    terms = title_terms | technology_mentions(posting.description)
    if "mern" in words or re.search(r"\bmern stack\b", posting.description, re.I):
        terms.update(("React", "Node.js"))
    if REACT_AND_NODE <= terms:
        terms.add("JavaScript")
    if not set(request.required_technologies) <= terms:
        return False
    if words & OTHER_STACKS and not REACT_AND_NODE <= title_terms:
        return False
    if matches_role(posting.title, expected):
        return True
    return (
        expected == FULL_STACK_ROLE
        and bool(words & {"developer", "engineer"})
        and not words & OTHER_OCCUPATIONS
        and ("mern" in words or REACT_AND_NODE <= title_terms)
    )
