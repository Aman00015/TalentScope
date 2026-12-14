"""Conservative intake for explicit requests while model providers are unavailable."""

import re

from app.schemas import Clarification, HiringRequest, IntakeDraft
from app.services.adzuna import MARKETS
from app.services.locations import COUNTRIES, REGIONS, country_names, location_parts
from app.services.titles import canonical, role_words

ROLE_QUESTION = "Which role or specialty are you hiring for?"
LOCATION_QUESTION = "Which city, region or country should the search cover?"
SINGLE_CITY_QUESTION = "Which one of those cities should this search cover?"
WORK_MODE_QUESTION = "Which work arrangement should be required: remote, hybrid, on-site, or any?"
CITIES = {
    "amsterdam": "nl",
    "austin": "us",
    "bangalore": "in",
    "bengaluru": "in",
    "banglore": "in",
    "berlin": "de",
    "boise": "us",
    "boston": "us",
    "bombay": "in",
    "chicago": "us",
    "dallas": "us",
    "delhi": "in",
    "dublin": "ie",
    "houston": "us",
    "hyderabad": "in",
    "london": "gb",
    "madrid": "es",
    "melbourne": "au",
    "mumbai": "in",
    "new york city": "us",
    "new delhi": "in",
    "pune": "in",
    "san francisco": "us",
    "seattle": "us",
    "san antonio": "us",
    "sydney": "au",
    "tokyo": "jp",
    "toronto": "ca",
    "vancouver": "ca",
}
CITY_ALIASES = {"banglore": "Bengaluru", "bombay": "Mumbai"}
CITY_EQUIVALENTS = CITY_ALIASES | {"bangalore": "Bengaluru", "new delhi": "Delhi"}
CITY_SUFFIX = re.compile(
    r"^(.+?)\s+("
    + "|".join(re.escape(city) for city in sorted(CITIES, key=len, reverse=True))
    + r")$",
    re.IGNORECASE,
)
LOCATION_WORDING = re.compile(
    r"\b(cit(?:y|ies)|location|market|countr(?:y|ies)|region|scope|statewide|where)\b", re.I
)
ROLE_WORDING = re.compile(r"\b(role|specialty|discipline|title)\b", re.I)
SEARCH_WINDOW = re.compile(r"\b(?:last|past|previous) (\d{1,4}) (days?|weeks?|months?)\b")
CURRENCY_CODE = re.compile(r"\b(?:" + "|".join(sorted(set(MARKETS.values()))) + r")\b", re.I)
EMPLOYMENT_WORDING = re.compile(r"\b(full time|part time|permanent|contract)\b")
ROLE_TYPOS = {
    "enginner": "engineer",
    "enginer": "engineer",
    "engneer": "engineer",
    "engineeer": "engineer",
    "devloper": "developer",
    "develper": "developer",
    "sofware": "software",
}
ROLE_TYPO = re.compile(r"\b(?:" + "|".join(ROLE_TYPOS) + r")\b", re.I)
OCCUPATIONS = set(
    "accountant administrator analyst architect assistant associate consultant developer designer "
    "director editor engineer intern journalist manager nurse officer operator pharmacist recruiter "
    "scientist specialist teacher technician therapist tuner writer".split()
) | {"analista", "backend", "frontend", "fullstack", "lead"}
ROLE_PREFIX = re.compile(
    r"^(?:so )?(?:(?:i(?:'m| am) )?(?:hiring|looking|searching) (?:for )?|(?:i )?(?:need|want) |busco )"
    r"(?:(?:an?|un[ao]?) )?",
    re.IGNORECASE,
)
VAGUE = {
    "any",
    "anywhere",
    "anything",
    "either",
    "i do not know",
    "i don t know",
    "not sure",
    "whatever",
}


def normalize_role_spelling(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        word = match[0]
        correction = ROLE_TYPOS[word.lower()]
        return correction.title() if word.istitle() else correction

    return ROLE_TYPO.sub(replace, text)


def parse_role(text: str, previous: str | None = None) -> str | None:
    title = normalize_role_spelling(ROLE_PREFIX.sub("", text).strip(" ,.!?"))
    if previous and canonical(previous) in {"engineer", "engineering"}:
        specialty = canonical(title).removesuffix(" engineering")
        if specialty in {"chemical", "civil", "electrical", "mechanical", "software"}:
            return f"{specialty.title()} Engineer"
    if 0 < len(title) <= 140 and len(title.split()) <= 10 and role_words(title) & OCCUPATIONS:
        if re.fullmatch(r"[\w][\w .+#&/\-]*", title) and not re.search(
            r"\b(?:and|or)\b", title, re.I
        ):
            return title if not title.islower() else title.title()
    return None


def bare_city_request(text: str) -> tuple[str, str] | None:
    """Parse a known city following a role when there is no location delimiter."""
    match = CITY_SUFFIX.fullmatch(" ".join(text.strip(" ,.!?").split()))
    if match and not re.search(r"[,;]|\b(?:in|en)\b", match[1], re.I):
        if role := parse_role(match[1]):
            return role, match[2]
    return None


def multiple_cities(text: str) -> bool:
    cities = set()
    for part in re.split(r"[,;/]|\b(?:and|or)\b", text, flags=re.I):
        part = re.split(r"\s+(?:based in|in|en)\s+", part, flags=re.I)[-1]
        name = canonical(part)
        if name not in CITIES:
            parsed = bare_city_request(part)
            name = canonical(parsed[1]) if parsed else ""
        if name in CITIES:
            cities.add(CITY_EQUIVALENTS.get(name, name.title()))
    return len(cities) > 1


def latest_answer(history: list[Clarification], wording: re.Pattern[str]) -> str | None:
    return next(
        (
            answer
            for exchange in reversed(history)
            for question, answer in zip(exchange.questions, exchange.answers, strict=True)
            if answer and wording.search(question)
        ),
        None,
    )


def explicit_preferences(texts: list[str]) -> dict:
    """Recognize common explicit values even when structured intake misses them."""
    updates = {}
    for raw in texts:
        text = canonical(raw)
        currencies = {match.upper() for match in CURRENCY_CODE.findall(raw)}
        if len(currencies) == 1:
            updates["currency"] = currencies.pop()
        employment = {
            match[0]
            for match in EMPLOYMENT_WORDING.finditer(text)
            if not re.search(r"\b(?:no|not|without) $", text[: match.start()])
        }
        if len(employment) == 1:
            updates["employment"] = employment.pop().replace(" ", "_")
        if match := SEARCH_WINDOW.search(text):
            unit = {"d": 1, "w": 7, "m": 30}[match[2][0]]
            updates["search_days"] = max(7, min(90, int(match[1]) * unit))
    return updates


def _region(text: str) -> str | None:
    name = canonical(text)
    return next((code for code, regions in REGIONS.items() if name in regions.values()), None)


def parse_location(text: str, previous: HiringRequest | None = None) -> tuple[str, str, str] | None:
    text = text.strip(" ,.!?")
    text = re.sub(
        r"^(?:throughout|across|anywhere in|all of|only in)\s+|\s+(?:state|province|region)[- ]?wide$",
        "",
        text,
        flags=re.I,
    )
    if not text or len(text) > 140 or canonical(text) in VAGUE or multiple_cities(text):
        return None
    raw_parts = [part.strip() for part in text.split(",") if part.strip()]
    if not raw_parts:
        return None
    last = canonical(raw_parts[-1])
    country = next((code for code in COUNTRIES if last in country_names(code) - {code}), None)
    if len(raw_parts) == 1 and text.isupper() and last in COUNTRIES:
        country = last
    if country and len(raw_parts) == 1:
        return raw_parts[0], country, "country"
    city = canonical(raw_parts[0])
    city_country = CITIES.get(city)
    region_country = _region(raw_parts[-1])
    if not country and len(raw_parts) > 1:
        country = (
            region_country
            or (city_country if city_country == last else None)
            or next((code for code, regions in REGIONS.items() if last in regions), None)
            or (last if last in COUNTRIES else city_country)
        )
    if not country and (parts := location_parts(text, "us")) != raw_parts:
        raw_parts, country = parts, "us"
    if len(raw_parts) == 1 and not city_country and region_country:
        return raw_parts[0], region_country, "region"
    country = country or city_country
    if not country or not all(re.fullmatch(r"[\w][\w .’'\-]*", part) for part in raw_parts):
        return None
    if city_country:
        raw_parts[0] = CITY_ALIASES.get(city, city.title())
    if (
        previous
        and previous.location
        and previous.country == country
        and len(raw_parts) == 1
        and (previous.scope == "region" or _region(previous.location) == country)
    ):
        raw_parts.append(previous.location)
    return ", ".join(raw_parts), country, "local"


def local_intake(
    text: str, history: list[Clarification], previous: HiringRequest | None
) -> IntakeDraft:
    headline = re.split(r"[;.!?]\s+", text.lstrip(), maxsplit=1)[0]
    mode = re.match(r"^(remote|hybrid|on[- ]?site)(?:\s+(?:only|required))?:\s*", headline, re.I)
    if mode:
        headline = headline[mode.end() :]
    parts = re.split(r"\s+(?:based in|in|en)\s+|\s*,+\s*", headline, maxsplit=1, flags=re.I)
    if len(parts) == 1 and (bare := bare_city_request(headline)):
        parts = list(bare)
    role = previous.role if previous else parse_role(parts[0])
    place = None
    if previous and previous.location and previous.country and previous.scope:
        place = (previous.location, previous.country, previous.scope)
    if not place and len(parts) == 2:
        place = parse_location(parts[1], previous)
    if history:
        exchange = history[-1]
        for question, answer in zip(exchange.questions, exchange.answers, strict=True):
            if ROLE_WORDING.search(question):
                role = parse_role(answer, role) or role
            elif LOCATION_WORDING.search(question):
                place = parse_location(answer, previous) or place
    details = previous.model_dump() if previous else {}
    location, country, scope = place or (None, None, None)
    details.update(role=role, location=location, country=country, scope=scope)
    if mode:
        work_mode = mode[1].lower()
        details["work_mode"] = "on-site" if work_mode in {"on site", "onsite"} else work_mode
    details.update(explicit_preferences([text]))
    return IntakeDraft(
        request=HiringRequest.model_validate(details),
        assumptions=[
            "Model intake was unavailable. Intake used explicit request fields and clarification answers."
        ],
    )
