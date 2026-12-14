"""Normalize place names and qualifiers shared by intake and provider matching."""

import re

from app.services.titles import canonical

COUNTRIES = {
    "at": ("Austria", "Österreich"),
    "au": ("Australia",),
    "be": ("Belgium", "Belgique", "België"),
    "br": ("Brazil", "Brasil"),
    "ca": ("Canada",),
    "ch": ("Switzerland", "Schweiz", "Suisse"),
    "de": ("Germany", "Deutschland"),
    "es": ("Spain", "España"),
    "fr": ("France",),
    "gb": ("United Kingdom", "UK", "U.K.", "Great Britain"),
    "in": ("India",),
    "it": ("Italy", "Italia"),
    "jp": ("Japan",),
    "mx": ("Mexico", "México"),
    "nl": ("Netherlands", "Nederland"),
    "nz": ("New Zealand",),
    "pl": ("Poland", "Polska"),
    "se": ("Sweden", "Sverige"),
    "sg": ("Singapore",),
    "us": ("United States", "USA", "U.S.", "U.S.A.", "United States of America"),
    "za": ("South Africa",),
}
REGIONS = {
    "us": dict(
        pair.split("=")
        for pair in (
            "al=alabama|ak=alaska|az=arizona|ar=arkansas|ca=california|co=colorado|"
            "ct=connecticut|de=delaware|dc=district of columbia|fl=florida|ga=georgia|hi=hawaii|"
            "id=idaho|il=illinois|in=indiana|ia=iowa|ks=kansas|ky=kentucky|la=louisiana|"
            "me=maine|md=maryland|ma=massachusetts|mi=michigan|mn=minnesota|ms=mississippi|"
            "mo=missouri|mt=montana|ne=nebraska|nv=nevada|nh=new hampshire|nj=new jersey|"
            "nm=new mexico|ny=new york|nc=north carolina|nd=north dakota|oh=ohio|ok=oklahoma|"
            "or=oregon|pa=pennsylvania|ri=rhode island|sc=south carolina|sd=south dakota|"
            "tn=tennessee|tx=texas|ut=utah|vt=vermont|va=virginia|wa=washington|"
            "wv=west virginia|wi=wisconsin|wy=wyoming"
        ).split("|")
    ),
    "ca": dict(
        ab="alberta",
        bc="british columbia",
        mb="manitoba",
        nb="new brunswick",
        nl="newfoundland and labrador",
        ns="nova scotia",
        nt="northwest territories",
        nu="nunavut",
        on="ontario",
        pe="prince edward island",
        qc="quebec",
        sk="saskatchewan",
        yt="yukon",
    ),
}


def country_names(country: str) -> set[str]:
    return {country, *(canonical(name) for name in COUNTRIES.get(country, ()))}


def location_names(place: str) -> tuple[str, ...]:
    name = canonical(place)
    if name in ("bangalore", "bengaluru"):
        return ("bangalore", "bengaluru")
    if name in ("bombay", "mumbai"):
        return ("mumbai", "bombay")
    return (name,)


def location_parts(location: str, country: str) -> list[str]:
    parts = [part.strip() for part in location.split(",") if part.strip()]
    if parts and (match := re.fullmatch(r"(.+?)\s+([A-Z]{2})", parts[0])):
        if match[2].lower() in REGIONS.get(country, {}):
            parts[:1] = [match[1], match[2]]
    return parts


def location_levels(parts: list[str], country: str) -> set[str]:
    regions = REGIONS.get(country, {})
    levels = {canonical(part) for value in parts for part in location_parts(value, country)}
    return {regions.get(level, level) for level in levels if level}


def location_qualifiers(parts: list[str], country: str) -> set[str]:
    regional_parts = [part for part in parts if canonical(part) not in country_names(country)]
    return location_levels(regional_parts, country)
