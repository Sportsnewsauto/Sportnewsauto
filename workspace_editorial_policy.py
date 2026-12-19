"""Workspace-scoped editorial preferences for RSS story selection.

An empty instruction field preserves the platform's normal all-category behaviour.
Only a workspace that explicitly asks to exclude a topic gets that topic filtered.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit
from typing import Any


_EXCLUSION_CUES = (
    "never", "no", "exclude", "excluding", "avoid", "without", "prohibit",
    "prohibited", "must not", "do not", "don't", "nothing to do with",
    "not interested in", "not include", "not cover", "must exclude",
)
_TOPIC_TERMS = {
    "sports": r"(?:sports?|sporting|athletics?)",
    "entertainment": r"(?:entertainment|celebrity|celebrities|hollywood|pop culture)",
}
_SPORTS_RE = re.compile(
    r"\b(?:sports?|sporting|athletics?|football|soccer|basketball|baseball|"
    r"hockey|tennis|golf|cricket|rugby|boxing|wrestling|volleyball|badminton|"
    r"lacrosse|motorsports?|formula\s*1|f1|nascar|ufc|mma|nfl|nba|mlb|nhl|"
    r"wnba|ncaa|fifa|uefa|olympics?|olympian|paralympics?|world cup|"
    r"super bowl|march madness|stanley cup|premier league|champions league|"
    r"transfer window|playoffs?|grand prix|quarterback|running back|"
    r"wide receiver|linebacker|goalkeeper|striker|pitcher|home run|"
    r"touchdown|field goal|head coach|draft pick)\b",
    re.IGNORECASE,
)
_ENTERTAINMENT_RE = re.compile(
    r"\b(?:entertainment|celebrit(?:y|ies)|hollywood|actors?|actresses|"
    r"singers?|musicians?|music|albums?|movies?|films?|television|tv shows?|"
    r"streaming series|reality shows?|box office|red carpet|oscars?|"
    r"academy awards?|grammys?|emmys?|tony awards?|golden globes?|"
    r"concerts?|pop stars?|comedian|stand[ -]?up comedy|celebrity gossip|"
    r"influencers?|showbiz|video games?|gaming|esports?)\b",
    re.IGNORECASE,
)
_POLITICS_RE = re.compile(
    r"\b(?:politics|political|elections?|electoral|voting|ballot|campaign|"
    r"white house|president|presidential|administration|congress|congressional|"
    r"senate|senator|house of representatives|lawmakers?|legislators?|"
    r"supreme court|federal court|department of justice|attorney general|"
    r"legislation|executive order|federal government|government policy|"
    r"immigration policy|border policy|tax policy|federal budget|"
    r"government shutdown|impeachment|republicans?|democrats?|democratic party|"
    r"gop|bipartisan|state department|pentagon|federal agency|court ruling|"
    r"justice department|governors?|mayors?|tariffs?|foreign policy)\b",
    re.IGNORECASE,
)
_POLITICS_PREFERENCE_RE = re.compile(
    r"\b(?:mainly|primarily|mostly|priority|priorit(?:y|ize|ise)|focus(?:ed)?|"
    r"emphasis|emphasize|emphasise|first|chiefly)\b",
    re.IGNORECASE,
)
_US_FOCUS_RE = re.compile(r"\b(?:u\.?s\.?a?\.?|united states|american(?:s)?)\b", re.IGNORECASE)
_SPORTS_SOURCE_RE = re.compile(
    r"\b(?:sports?|sporting|athletics?|espn|nfl|nba|mlb|nhl|wnba|ncaa|"
    r"fifa|uefa|olympics?|football|soccer|basketball|baseball|hockey|"
    r"tennis|golf|cricket|rugby|motorsports?|formula\s*1|f1)\b",
    re.IGNORECASE,
)
_ENTERTAINMENT_SOURCE_RE = re.compile(
    r"\b(?:entertainment|celebrity|celebrities|hollywood|movies?|films?|music|"
    r"television|variety|deadline|rolling stone|billboard|tmz|showbiz)\b",
    re.IGNORECASE,
)
_SPORTS_DOMAINS = {
    "espn.com", "sports.yahoo.com", "cbssports.com", "si.com",
    "theathletic.com", "nfl.com", "nba.com", "mlb.com", "nhl.com",
    "formula1.com", "espncricinfo.com", "autosport.com",
}
_ENTERTAINMENT_DOMAINS = {
    "variety.com", "hollywoodreporter.com", "deadline.com",
    "rollingstone.com", "tmz.com", "people.com", "eonline.com",
    "ew.com", "billboard.com", "pitchfork.com",
}


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        return " ".join(str(item) for item in value if item is not None)
    return ""


def _excluded_by_instruction(topic: str, instructions: str) -> bool:
    body = " ".join(str(instructions or "").split())
    if not body:
        return False
    topic_pattern = _TOPIC_TERMS[topic]
    for cue in _EXCLUSION_CUES:
        pattern = re.compile(
            r"\b" + re.escape(cue) + r"\b[\w\s,;:/&'’-]{0,140}?\b" + topic_pattern + r"\b",
            re.IGNORECASE,
        )
        if pattern.search(body):
            return True
    return False


def excludes_sports(instructions: str) -> bool:
    return _excluded_by_instruction("sports", instructions)


def excludes_entertainment(instructions: str) -> bool:
    return _excluded_by_instruction("entertainment", instructions)


def politics_is_priority(instructions: str) -> bool:
    body = str(instructions or "")
    return bool(_POLITICS_PREFERENCE_RE.search(body) and _POLITICS_RE.search(body))


def resolve_news_coverage_region(configured_region: str, instructions: str) -> str:
    """Treat explicit U.S.-news instructions as U.S. coverage when region is unset/global."""
    region = str(configured_region or "global").strip()
    if region.casefold() not in {"", "global", "world", "worldwide"}:
        return region
    body = str(instructions or "")
    if _US_FOCUS_RE.search(body) and re.search(
        r"\b(?:news|coverage|politics|government|headlines|reporting)\b",
        body,
        re.IGNORECASE,
    ):
        return "US"
    return region or "global"


def _host(url: str) -> str:
    try:
        parsed = urlsplit(url if "://" in url else f"https://{url}")
        host = (parsed.hostname or "").casefold().strip(".")
        return host[4:] if host.startswith("www.") else host
    except ValueError:
        return ""


def _is_domain_or_subdomain(host: str, domains: set[str]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def excluded_feed_reason(feed: dict[str, Any] | None, instructions: str) -> str | None:
    """Skip a dedicated sports/entertainment feed only when this workspace excludes it."""
    if not isinstance(feed, dict):
        return None
    name = " ".join(_text(feed.get("name")).split())
    url = _text(feed.get("url") or feed.get("feed_url"))
    category = " ".join(filter(None, (
        _text(feed.get("sport")),
        _text(feed.get("league")),
        _text(feed.get("category")),
        _text(feed.get("categories")),
    )))
    decoded_url = unquote(url).casefold()
    host = _host(url)
    source_text = f"{name} {category}"

    if excludes_sports(instructions) and (
        _SPORTS_SOURCE_RE.search(source_text)
        or _is_domain_or_subdomain(host, _SPORTS_DOMAINS)
        or re.search(r"(?:^|/)(?:sports?|sport|football|soccer|basketball|baseball|hockey|tennis|golf|cricket|rugby|motorsports?)(?:/|$)", decoded_url, re.I)
        or re.search(r"[?&](?:q|topic|section)=[^&]*(?:sports?|football|soccer|basketball)", decoded_url, re.I)
    ):
        return "sports_feed"
    if excludes_entertainment(instructions) and (
        _ENTERTAINMENT_SOURCE_RE.search(source_text)
        or _is_domain_or_subdomain(host, _ENTERTAINMENT_DOMAINS)
        or re.search(r"(?:^|/)(?:entertainment|celebrit(?:y|rities)|hollywood|movies?|films?|music|television|pop-culture)(?:/|$)", decoded_url, re.I)
        or re.search(r"[?&](?:q|topic|section)=[^&]*(?:entertainment|celebrity|hollywood|movies|music)", decoded_url, re.I)
    ):
        return "entertainment_feed"
    return None


def excluded_story_reason(story: dict[str, Any] | None, instructions: str) -> str | None:
    """Reject a story on title/category evidence only when this workspace excludes that topic."""
    if not isinstance(story, dict):
        return None
    title = _text(story.get("title"))
    categories = _text(story.get("categories") or story.get("category"))
    if excludes_sports(instructions) and (
        _SPORTS_RE.search(title) or _SPORTS_RE.search(categories)
    ):
        return "sports_story"
    if excludes_entertainment(instructions) and (
        _ENTERTAINMENT_RE.search(title) or _ENTERTAINMENT_RE.search(categories)
    ):
        return "entertainment_story"
    return None


def is_priority_politics_story(story: dict[str, Any] | None, instructions: str) -> bool:
    """Return True only when this workspace asks for politics-first coverage."""
    if not politics_is_priority(instructions) or not isinstance(story, dict):
        return False
    title = _text(story.get("title"))
    categories = _text(story.get("categories") or story.get("category"))
    source = _text(story.get("source"))
    return bool(_POLITICS_RE.search(f"{title} {categories} {source}"))
