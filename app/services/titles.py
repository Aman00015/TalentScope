"""Normalize title spelling and preserve distinctions between hiring roles."""

import re
import unicodedata

TITLE_ALIASES = {
    "ai engineer": ("artificial intelligence engineer",),
    "backend engineer": (
        "backend developer",
        "backend software engineer",
        "backend software developer",
    ),
    "cplusplus developer": (
        "cplusplus engineer",
        "cplusplus software engineer",
        "cplusplus software developer",
    ),
    "csharp developer": (
        "csharp engineer",
        "csharp software engineer",
        "csharp software developer",
    ),
    "data analyst": ("analytics analyst", "data analysis specialist"),
    "frontend engineer": (
        "frontend developer",
        "frontend software engineer",
        "frontend software developer",
    ),
    "fullstack engineer": (
        "fullstack developer",
        "fullstack software engineer",
        "fullstack software developer",
    ),
    "machine learning engineer": ("ml engineer",),
    "qa engineer": ("quality assurance engineer",),
    "registered nurse": ("rn",),
    "site reliability engineer": ("sre",),
    "software engineer": ("software developer", "software development engineer", "sde", "swe"),
    "software engineer intern": (
        "software engineering intern",
        "software engineering internship",
        "software development intern",
        "software development internship",
    ),
    "ux designer": ("user experience designer",),
}
ALIASES = {alias: title for title, aliases in TITLE_ALIASES.items() for alias in aliases}
ALIAS_PATTERN = re.compile(r"\b(?:" + "|".join(map(re.escape, ALIASES)) + r")\b")
LEVELS = {"sr": "senior", "jr": "junior"}
LEVEL_PREFIX = re.compile(
    r"^(senior|sr|junior|jr|entry level|mid level|principal|staff|lead) (?=\S)"
)
TITLES_WITH_LEVEL_WORDS = ("lead generation ", "staff accountant")
OTHER_OCCUPATIONS = {
    "architect",
    "consultant",
    "director",
    "intern",
    "internship",
    "manager",
    "recruiter",
    "scientist",
    "tester",
}
WEB_DISCIPLINES = {"backend", "frontend", "fullstack"}
SOFTWARE_SPECIALTIES = {
    "ai",
    "backend",
    "data",
    "devops",
    "embedded",
    "firmware",
    "frontend",
    "fullstack",
    "infrastructure",
    "mobile",
    "platform",
    "qa",
    "security",
    "test",
    "ui",
    "ux",
    "machine",
    "reliability",
}


def canonical(text: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text.casefold())))


def title_query_key(title: str) -> str:
    # Preserve meaningful punctuation when comparing titles and deduplicating search terms.
    text = unicodedata.normalize("NFKC", title.casefold())
    text = re.sub(r"(?<!\w)c\+\+", "cplusplus ", text)
    text = re.sub(r"(?<!\w)c#", "csharp ", text)
    text = re.sub(r"\.net\b", " dotnet ", text)
    return canonical(text)


def seniority_in_title(title: str) -> str | None:
    text = title_query_key(title)
    if not text.startswith(TITLES_WITH_LEVEL_WORDS) and (match := LEVEL_PREFIX.match(text)):
        level = match[1]
        return LEVELS.get(level, level)
    return None


def role_words(title: str) -> set[str]:
    text = title_query_key(title)
    if not text.startswith(TITLES_WITH_LEVEL_WORDS):
        text = LEVEL_PREFIX.sub("", text)
    text = re.sub(r"\b(back|front) end\b", r"\1end", text)
    text = re.sub(r"\bfull stack\b", "fullstack", text)
    text = ALIAS_PATTERN.sub(lambda match: ALIASES[match[0]], text)
    return set(re.sub(r"\binternship\b", "intern", text).split())


def known_title_variants(role: str) -> tuple[str, ...]:
    if role_words(role) == {"software", "engineer", "intern"}:
        return (
            "Software Engineer Intern",
            "Software Engineering Intern",
            "SDE Intern",
            "Software Developer Intern",
            "Software Development Intern",
        )
    return ()


def mentions_internship(text: str, role: str) -> bool:
    """Recognize an internship qualifier attached to the role or one of its aliases."""
    expected = role_words(role)
    names = {title_query_key(role), *(alias for alias in ALIASES if role_words(alias) == expected)}
    names.update(
        alias.rsplit(" ", 1)[0]
        for alias in ALIASES
        if alias.endswith((" intern", " internship")) and role_words(alias) == expected | {"intern"}
    )
    names.discard("")
    if not names:
        return False
    titles = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    qualifier = r"intern(?:ship)?"
    pattern = rf"\b(?:(?:{titles}) {qualifier}|{qualifier} (?:(?:for|as) )?(?:an? )?(?:{titles}))\b"
    text = title_query_key(text)
    return any(
        not re.search(r"\b(?:no|not|exclude|without)(?: any| a| an)? $", text[: match.start()])
        for match in re.finditer(pattern, text)
    )


def equivalent_title(candidate: str, role: str, seniority: str | None = None) -> bool:
    level = seniority_in_title(candidate)
    expected_level = canonical(seniority) if seniority else seniority_in_title(role)
    expected_level = LEVELS.get(expected_level, expected_level)
    return (not level or level == expected_level) and role_words(candidate) == role_words(role)


def matches_role(title: str, expected: set[str]) -> bool:
    words = role_words(title)
    if not expected or not expected <= words:
        return False
    added = words - expected
    if added & OTHER_OCCUPATIONS:
        return False
    if expected & WEB_DISCIPLINES:
        incompatible = {"qa", "test"}
        if "fullstack" not in expected:
            incompatible |= WEB_DISCIPLINES - expected
        return not added & incompatible
    return not ("software" in expected and "engineer" in expected and added & SOFTWARE_SPECIALTIES)
