"""Publication-name guard shared by Podcasti's generation pipeline.

The language-model prompts prohibit naming any external publication or media
outlet. This module adds a deterministic final check for the configured feed
names and the hostnames actually used by the selected source.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

GENERIC_FEED_LABELS = {
    "news", "world news", "latest news", "sports", "sport", "football",
    "soccer", "basketball", "business", "technology", "tech", "science",
    "health", "history", "education", "entertainment", "lifestyle",
    "travel", "culture", "politics", "finance", "podcast", "podcasts",
    "rss", "feed", "updates", "latest updates", "example",
}

LEADING_ARTICLES = ("the ", "a ", "an ")
GENERIC_HOST_LABELS = {
    "www", "feeds", "feed", "rss", "news", "sports", "sport", "api",
    "m", "mobile", "amp", "blog", "blogs",
}

# These abbreviations are also ordinary names for sports/leagues. They should
# not be blacklisted as standalone words merely because a configured feed is
# named "ESPN - MLB" or uses a league's official domain. The full publisher
# label and exact domain are still retained as prohibited terms.
AMBIGUOUS_SPORTS_ACRONYMS = frozenset({"mlb", "nba", "nfl", "nhl"})


def _clean_label(value: object) -> str:
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^>]*>", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" \t\r\n.,;:|/-_")
    return value


def _add_name_terms(terms: set[str], value: object) -> None:
    label = _clean_label(value)
    if not label:
        return

    normalized = label.casefold()
    if normalized in GENERIC_FEED_LABELS:
        return

    terms.add(normalized)
    without_article = normalized
    for article in LEADING_ARTICLES:
        if without_article.startswith(article):
            without_article = without_article[len(article):].strip()
            break
    if without_article and without_article not in GENERIC_FEED_LABELS:
        terms.add(without_article)

    # Preserve unambiguous initials/acronyms from feed labels such as "BBC
    # Sport" or "NPR News", without blocking ordinary short words.
    for token in re.findall(r"(?<!\w)[A-Z][A-Z0-9&+.-]{1,}(?!\w)", label):
        normalized_token = token.casefold()
        if (
            normalized_token not in GENERIC_FEED_LABELS
            and normalized_token not in AMBIGUOUS_SPORTS_ACRONYMS
        ):
            terms.add(normalized_token)


def _host_terms(terms: set[str], value: object) -> None:
    raw = _clean_label(value)
    if not raw:
        return
    try:
        parsed = urlsplit(raw if "://" in raw else f"https://{raw}")
        host = (parsed.hostname or "").casefold().strip(".")
    except ValueError:
        return
    if not host or "." not in host:
        return

    terms.add(host)
    parts = host.split(".")
    while parts and parts[0] in GENERIC_HOST_LABELS:
        parts.pop(0)
    if not parts:
        return

    # Handle common multi-label public suffixes such as co.uk and com.au.
    suffix_pairs = {"co", "com", "org", "net", "gov", "ac", "edu"}
    domain_parts = parts[-3:] if len(parts) >= 3 and parts[-2] in suffix_pairs else parts[-2:]
    registrable = ".".join(domain_parts)
    terms.add(registrable)

    brand = domain_parts[0]
    if (
        len(brand) >= 3
        and brand not in GENERIC_FEED_LABELS
        and brand not in AMBIGUOUS_SPORTS_ACRONYMS
    ):
        terms.add(brand)


def load_publication_terms(
    story: dict | None = None,
    config: dict | None = None,
    config_path: Path | None = None,
) -> list[str]:
    """Return names/domains of configured feeds and the selected source."""
    if config is None:
        path = config_path or (Path(__file__).resolve().parent / "config.json")
        try:
            import json
            config = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            config = {}

    terms: set[str] = set()
    if not isinstance(config, dict):
        config = {}
    feeds = config.get("rss_feeds", [])
    if isinstance(feeds, list):
        for feed in feeds:
            if not isinstance(feed, dict):
                continue
            _add_name_terms(terms, feed.get("name"))
            _host_terms(terms, feed.get("url"))

    if isinstance(story, dict):
        for key in ("source", "publisher", "publication"):
            _add_name_terms(terms, story.get(key))
        for key in ("url", "source_url", "feed_url"):
            _host_terms(terms, story.get(key))

    return sorted((term for term in terms if term), key=lambda term: (-len(term), term.casefold()))


def find_publication_mentions(text: str, publication_terms: list[str] | tuple[str, ...] | set[str] | None = None) -> list[str]:
    """Find configured publisher/feed names and domains in generated text."""
    if not text or not publication_terms:
        return []

    found = []
    occupied_spans = []
    for term in sorted(publication_terms, key=lambda item: -len(item)):
        candidate = _clean_label(term)
        if not candidate:
            continue
        pattern = re.compile(
            r"(?<![\w])" + re.escape(candidate) + r"(?![\w])",
            flags=re.IGNORECASE,
        )
        match = pattern.search(text)
        if not match:
            continue
        span = match.span()
        if any(span[0] < end and start < span[1] for start, end in occupied_spans):
            continue
        occupied_spans.append(span)
        found.append(match.group(0))
    return found

def assert_no_publication_mentions(
    text: str,
    publication_terms: list[str] | tuple[str, ...] | set[str] | None = None,
    *,
    field_name: str = "generated content",
) -> None:
    """Fail closed if generated content names a configured external source."""
    matches = find_publication_mentions(text, publication_terms)
    if matches:
        raise ValueError(
            f"{field_name} contains a configured external publication/feed name; "
            "generation stopped before publication."
        )
