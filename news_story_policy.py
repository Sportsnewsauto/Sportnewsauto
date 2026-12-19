"""Topic policy for Podcasti: politics-first US news, with hard sports/entertainment exclusions."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote, urlsplit


# Match unmistakable sports coverage in headlines. The filter deliberately avoids
# generic terms such as "game", "team", "match", or "score" on their own.
_SPORTS_HEADLINE = re.compile(
    r"\b(?:sports?|sporting|athletics?|football|soccer|basketball|baseball|"
    r"hockey|tennis|golf|cricket|rugby|boxing|wrestling|volleyball|badminton|"
    r"lacrosse|motorsports?|formula\s*1|f1|nascar|ufc|mma|nfl|nba|mlb|nhl|"
    r"wnba|ncaa|fifa|uefa|olympics?|olympian|paralympics?|world cup|"
    r"super bowl|march madness|stanley cup|premier league|champions league|"
    r"transfer window|playoffs?|grand prix|quarterback|running back|"
    r"wide receiver|linebacker|goalkeeper|striker|pitcher|home run|"
    r"touchdown|field goal|head coach|free agency signing|draft pick)\b",
    re.IGNORECASE,
)

_ENTERTAINMENT_HEADLINE = re.compile(
    r"\b(?:entertainment|celebrit(?:y|ies)|hollywood|actors?|actresses|"
    r"singers?|musicians?|music|albums?|movies?|films?|television|tv star|"
    r"streaming series|reality shows?|box office|red carpet|oscars?|"
    r"academy awards?|grammys?|emmys?|tony awards?|golden globes?|"
    r"concerts?|pop stars?|comedian|stand[ -]?up comedy|celebrity chef|"
    r"video games?|gaming|esports?)\b",
    re.IGNORECASE,
)

# Source/category/path matches are stronger than headline classification:
# these feeds are dedicated sports or entertainment sources, so do not fetch
# from them at all in the multi-workspace worker.
_SPORTS_SOURCE = re.compile(
    r"\b(?:sports?|sporting|athletics?|football|soccer|basketball|baseball|"
    r"hockey|tennis|golf|cricket|rugby|motorsports?|formula\s*1|f1|nascar|"
    r"espn|nfl|nba|mlb|nhl|wnba|ncaa|fifa|uefa|olympics?)\b",
    re.IGNORECASE,
)
_ENTERTAINMENT_SOURCE = re.compile(
    r"\b(?:entertainment|celebrit(?:y|ies)|hollywood|movies?|films?|music|"
    r"television|tv|variety|deadline|rolling stone|billboard|tmz)\b",
    re.IGNORECASE,
)
_SPORTS_PATH = re.compile(
    r"(?:^|/)(?:sports?|athletics?|football|soccer|basketball|baseball|hockey|"
    r"tennis|golf|cricket|rugby|motorsports?|racing)(?:/|$)",
    re.IGNORECASE,
)
_ENTERTAINMENT_PATH = re.compile(
    r"(?:^|/)(?:entertainment|celebrit(?:y|rities)|hollywood|movies?|films?|"
    r"music|television|tv|pop-culture)(?:/|$)",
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

# Political signals increase a story's selection priority. General US news
# remains eligible; this list does not make politics the only allowed topic.
_POLITICS_PRIORITY = re.compile(
    r"\b(?:politics|political|election|elections|electoral|campaign|campaigns|"
    r"voting|ballot|white house|congress|congressional|senate|senator|"
    r"house of representatives|lawmakers|legislators?|president|presidential|"
    r"administration|cabinet|governor|mayor|supreme court|federal court|"
    r"department of justice|attorney general|legislation|executive order|"
    r"federal government|government policy|immigration|border policy|"
    r"tax policy|federal budget|government shutdown|impeachment|republican|"
    r"democrat|democratic party|gop|bipartisan|state department|pentagon|"
    r"federal agency|court ruling|justice department)\b",
    re.IGNORECASE,
)


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple, set)):
        return " ".join(str(item) for item in value if item is not None)
    return ""


def _story_field_text(story: dict[str, Any], keys: tuple[str, ...]) -> str:
    return " ".join(_as_text(story.get(key)) for key in keys).strip()


def _domain_from_url(value: str) -> str:
    try:
        host = (urlsplit(value if "://" in value else f"https://{value}").hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except ValueError:
        return ""


def _is_domain_or_subdomain(host: str, domains: set[str]) -> bool:
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def excluded_topic_reason(story: dict[str, Any] | None) -> str | None:
    """Return a reason when a feed/story is sports or entertainment content."""
    if not isinstance(story, dict):
        return None

    source_text = _story_field_text(story, ("source", "publisher", "publication", "name"))
    category_text = _story_field_text(story, ("categories", "category", "sport", "league", "tags"))
    title = _as_text(story.get("title"))
    url_value = _story_field_text(story, ("url", "feed_url", "source_url"))
    decoded_url = unquote(url_value).lower()
    host = _domain_from_url(url_value)

    if _SPORTS_SOURCE.search(source_text) or _SPORTS_SOURCE.search(category_text):
        return "sports_source_or_category"
    if _ENTERTAINMENT_SOURCE.search(source_text) or _ENTERTAINMENT_SOURCE.search(category_text):
        return "entertainment_source_or_category"
    if _is_domain_or_subdomain(host, _SPORTS_DOMAINS) or _SPORTS_PATH.search(decoded_url):
        return "sports_source_or_section"
    if _is_domain_or_subdomain(host, _ENTERTAINMENT_DOMAINS) or _ENTERTAINMENT_PATH.search(decoded_url):
        return "entertainment_source_or_section"
    if _SPORTS_HEADLINE.search(title):
        return "sports_headline"
    if _ENTERTAINMENT_HEADLINE.search(title):
        return "entertainment_headline"

    return None


def feed_exclusion_reason(feed: dict[str, Any] | None) -> str | None:
    """Apply the source-level exclusion before an RSS feed is fetched."""
    if not isinstance(feed, dict):
        return None
    return excluded_topic_reason({
        "source": feed.get("name") or feed.get("source") or "",
        "url": feed.get("url") or feed.get("feed_url") or "",
        "sport": feed.get("sport") or "",
        "league": feed.get("league") or "",
        "categories": feed.get("categories") or [],
    })


def is_politics_story(story: dict[str, Any] | None) -> bool:
    """Whether a story is political and should be selected ahead of general US news."""
    if not isinstance(story, dict):
        return False
    text = " ".join((
        _as_text(story.get("title")),
        _as_text(story.get("categories")),
        _as_text(story.get("source")),
    ))
    return bool(_POLITICS_PRIORITY.search(text))


# Strong signals that an RSS item is an ad, coupon page, or affiliate offer.
_PROMOTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "promotion_code",
        re.compile(
            r"\b(?:promo(?:tional)?|coupon|voucher|referral|discount|bonus)\s+code\b"
            r"|\buse\s+(?:the\s+)?(?:promo(?:tional)?\s+|coupon\s+|voucher\s+|referral\s+|discount\s+|bonus\s+)?code\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sponsored_or_affiliate_content",
        re.compile(
            r"\b(?:sponsored(?:\s+(?:content|post|article))?|paid\s+partnership|"
            r"advertorial|promotional\s+content|affiliate\s+(?:content|link|offer)|"
            r"partner\s+content)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sign_up_or_deposit_offer",
        re.compile(
            r"\b(?:sign[ -]?up\s+(?:bonus|offer)|welcome\s+(?:bonus|offer)|"
            r"deposit\s+(?:bonus|match)|risk[ -]?free\s+bets?|free\s+bets?|"
            r"bet\s+credits|odds\s+boost)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "cash_bonus_offer",
        re.compile(
            r"(?:\b(?:get|claim|receive|unlock|redeem|earn|grab)\b[^.]{0,55})?"
            r"(?:[$£€]\s?\d{1,6}(?:[,.]\d{1,2})?|\b\d{1,6}\s?(?:USD|GBP|EUR|dollars?)\b)"
            r"\s*(?:welcome\s+|sign[ -]?up\s+|cash\s+|free\s+)?"
            r"(?:bonus|betting\s+credits?|free\s+bets?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "promotional_call_to_action",
        re.compile(
            r"\b(?:claim\s+(?:your\s+)?offer|join\s+now|sign\s+up\s+today|"
            r"register\s+now|bet\s+now|redeem\s+your\s+offer)\b",
            re.IGNORECASE,
        ),
    ),
)


def promotional_story_reason(story: dict[str, Any] | None) -> str | None:
    """Return the first high-confidence advertising signal, or None for editorial content."""
    if not isinstance(story, dict):
        return None

    title = str(story.get("title") or "")
    summary = str(story.get("summary") or "")
    text = f"{title}\n{summary}".strip()

    if not text:
        return None

    for reason, pattern in _PROMOTION_PATTERNS:
        if pattern.search(text):
            return reason

    return None


def is_promotional_story(story: dict[str, Any] | None) -> bool:
    """Whether a story is clearly an ad, coupon, or affiliate promotion."""
    return promotional_story_reason(story) is not None
