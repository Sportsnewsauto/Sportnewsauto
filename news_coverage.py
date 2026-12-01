"""Conservative per-workspace geographic filtering for RSS story selection.

Coverage filtering intentionally errs on the side of skipping an ambiguous story:
a workspace configured for a country should not receive an unrelated foreign
headline merely because it appeared in one of its broad publisher feeds.
"""
from __future__ import annotations

import re
from typing import Any


REGION_ALIASES = {
    "": "global",
    "global": "global",
    "world": "global",
    "worldwide": "global",
    "us": "US",
    "usa": "US",
    "united states": "US",
    "united states of america": "US",
    "ke": "KE",
    "kenya": "KE",
    "gb": "GB",
    "uk": "GB",
    "united kingdom": "GB",
    "britain": "GB",
    "ca": "CA",
    "canada": "CA",
    "au": "AU",
    "australia": "AU",
    "in": "IN",
    "india": "IN",
    "za": "ZA",
    "south africa": "ZA",
    "ng": "NG",
    "nigeria": "NG",
    "gh": "GH",
    "ghana": "GH",
    "nz": "NZ",
    "new zealand": "NZ",
    "ie": "IE",
    "ireland": "IE",
}

# These terms are intentionally high-signal country/demonym/place names. For
# US coverage, US states, large cities and federal institutions are included
# so a story does not have to literally say "United States".
REGION_TERMS = {
    "US": (
        "united states", "united states of america", "u.s.a", "u.s.", "usa",
        "american", "americans", "u.s. government", "us government",
        "white house", "capitol hill", "congress", "senate",
        "house of representatives", "supreme court", "federal reserve",
        "wall street", "pentagon", "fbi", "cia", "department of justice",
        "homeland security", "department of defense", "irs", "sec",
        "federal government", "federal officials", "us military",
        "new york", "los angeles", "chicago", "houston", "phoenix",
        "philadelphia", "san antonio", "san diego", "dallas", "san jose",
        "austin", "jacksonville", "san francisco", "seattle", "boston",
        "miami", "atlanta", "denver", "detroit", "las vegas", "portland",
        "orlando", "tampa", "minneapolis", "cleveland", "pittsburgh",
        "washington, d.c.", "washington dc", "district of columbia",
        "alabama", "alaska", "arizona", "arkansas", "california", "colorado",
        "connecticut", "delaware", "florida", "hawaii", "idaho", "illinois",
        "indiana", "iowa", "kansas", "kentucky", "louisiana", "maine",
        "maryland", "massachusetts", "michigan", "minnesota", "mississippi",
        "missouri", "montana", "nebraska", "nevada", "new hampshire",
        "new jersey", "new mexico", "new york state", "north carolina",
        "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania",
        "rhode island", "south carolina", "south dakota", "tennessee",
        "texas", "utah", "vermont", "virginia", "west virginia", "wisconsin",
        "wyoming",
    ),
    "KE": (
        "kenya", "kenyan", "nairobi", "mombasa", "kisumu", "nakuru",
        "eldoret", "thika", "nyeri", "kakamega", "garissa", "kilifi",
        "kenyan shilling", "parliament of kenya",
    ),
    "GB": (
        "united kingdom", "britain", "british", "england", "scotland",
        "wales", "northern ireland", "london", "manchester", "liverpool",
        "birmingham", "edinburgh", "glasgow", "belfast", "westminster",
        "downing street", "house of commons", "house of lords",
    ),
    "CA": (
        "canada", "canadian", "ottawa", "toronto", "montreal", "vancouver",
        "calgary", "edmonton", "winnipeg", "quebec", "ontario", "alberta",
    ),
    "AU": (
        "australia", "australian", "sydney", "melbourne", "canberra",
        "brisbane", "perth", "adelaide", "hobart", "darwin",
    ),
    "IN": (
        "india", "indian", "new delhi", "mumbai", "bengaluru", "bangalore",
        "chennai", "kolkata", "hyderabad", "ahmedabad", "pune",
    ),
    "ZA": (
        "south africa", "south african", "johannesburg", "cape town",
        "pretoria", "durban", "bloemfontein", "south african rand",
    ),
    "NG": ("nigeria", "nigerian", "lagos", "abuja", "kano", "ibadan"),
    "GH": ("ghana", "ghanaian", "accra", "kumasi", "tamale"),
    "NZ": ("new zealand", "new zealander", "auckland", "wellington", "christchurch"),
    "IE": ("ireland", "irish", "dublin", "cork", "galway", "limerick"),
    # Additional foreign-place signals, used to avoid accepting clearly
    # non-US stories that happen to contain one incidental US reference.
    "FR": ("france", "french", "paris", "marseille", "lyon"),
    "DE": ("germany", "german", "berlin", "munich", "frankfurt"),
    "ES": ("spain", "spanish", "madrid", "barcelona"),
    "IT": ("italy", "italian", "rome", "milan", "naples"),
    "CN": ("china", "chinese", "beijing", "shanghai", "shenzhen"),
    "JP": ("japan", "japanese", "tokyo", "osaka", "kyoto"),
    "RU": ("russia", "russian", "moscow", "st petersburg"),
    "UA": ("ukraine", "ukrainian", "kyiv", "odesa", "kharkiv"),
    "BR": ("brazil", "brazilian", "brasilia", "sao paulo", "rio de janeiro"),
    "MX": ("mexico", "mexican", "mexico city", "guadalajara", "monterrey"),
    "IL": ("israel", "israeli", "tel aviv", "jerusalem", "gaza", "west bank"),
    "IR": ("iran", "iranian", "tehran"),
    "SA": ("saudi arabia", "saudi", "riyadh", "jeddah"),
    "AE": ("united arab emirates", "emirati", "dubai", "abu dhabi"),
    "EG": ("egypt", "egyptian", "cairo", "alexandria"),
    "ET": ("ethiopia", "ethiopian", "addis ababa"),
    "UG": ("uganda", "ugandan", "kampala", "entebbe"),
    "TZ": ("tanzania", "tanzanian", "dar es salaam", "dodoma", "zanzibar"),
    "RW": ("rwanda", "rwandan", "kigali"),
    "SO": ("somalia", "somali", "mogadishu"),
    "SD": ("sudan", "sudanese", "khartoum"),
    "FR": ("france", "french", "paris", "marseille", "lyon"),
    "NL": ("netherlands", "dutch", "amsterdam", "rotterdam"),
    "BE": ("belgium", "belgian", "brussels"),
    "CH": ("switzerland", "swiss", "geneva", "zurich"),
    "TR": ("turkey", "turkish", "ankara", "istanbul"),
    "KR": ("south korea", "korean", "seoul", "busan"),
    "PK": ("pakistan", "pakistani", "islamabad", "karachi", "lahore"),
    "BD": ("bangladesh", "bangladeshi", "dhaka"),
    "SG": ("singapore", "singaporean"),
    "MY": ("malaysia", "malaysian", "kuala lumpur"),
    "ID": ("indonesia", "indonesian", "jakarta"),
    "PH": ("philippines", "filipino", "manila"),
    "TH": ("thailand", "thai", "bangkok"),
    "VN": ("vietnam", "vietnamese", "hanoi", "ho chi minh city"),
    "AR": ("argentina", "argentine", "buenos aires"),
    "CL": ("chile", "chilean", "santiago"),
    "CO": ("colombia", "colombian", "bogota"),
    "PE": ("peru", "peruvian", "lima"),
    "PL": ("poland", "polish", "warsaw"),
    "SE": ("sweden", "swedish", "stockholm"),
    "NO": ("norway", "norwegian", "oslo"),
    "DK": ("denmark", "danish", "copenhagen"),
    "FI": ("finland", "finnish", "helsinki"),
    "GR": ("greece", "greek", "athens"),
}


def normalize_region(region: Any) -> str:
    """Return a supported ISO-like region code or 'global'."""
    value = str(region or "global").strip().casefold()
    if value in REGION_ALIASES:
        return REGION_ALIASES[value]
    code = value.upper()
    return code if code in REGION_TERMS else "global"


def _term_pattern(term: str) -> re.Pattern[str]:
    escaped = re.escape(term.strip())
    # A final dot in abbreviations is optional; retain punctuation elsewhere.
    escaped = escaped.replace(r"\.", r"\.?")
    return re.compile(r"(?<![a-z0-9])" + escaped + r"(?![a-z0-9])", re.IGNORECASE)


_COMPILED_TERMS = {
    code: tuple(_term_pattern(term) for term in terms)
    for code, terms in REGION_TERMS.items()
}


def _matches(text: str, patterns: tuple[re.Pattern[str], ...]) -> int:
    return sum(1 for pattern in patterns if pattern.search(text))


def story_region_scores(story: dict[str, Any], region: Any) -> tuple[int, int]:
    """Return (target score, strongest competing-country score)."""
    code = normalize_region(region)
    if code == "global":
        return (1, 0)

    title = str(story.get("title") or "")
    summary = str(story.get("summary") or "")
    target_patterns = _COMPILED_TERMS.get(code)
    if not target_patterns:
        return (0, 0)

    target_score = (
        min(3, _matches(title, target_patterns)) * 3
        + min(3, _matches(summary, target_patterns))
    )
    competing_scores = []
    for other_code, patterns in _COMPILED_TERMS.items():
        if other_code == code:
            continue
        score = (
            min(3, _matches(title, patterns)) * 3
            + min(3, _matches(summary, patterns))
        )
        if score:
            competing_scores.append(score)
    return target_score, max(competing_scores, default=0)


def story_matches_region(story: dict[str, Any], region: Any) -> bool:
    """Require clear evidence that an article belongs to the requested region."""
    code = normalize_region(region)
    if code == "global":
        return True
    target_score, competing_score = story_region_scores(story, code)
    # A headline location/nationality is strong evidence. Summary-only signals
    # need at least two independent matches to avoid incidental name-drops.
    return target_score >= 3 and target_score > competing_score
