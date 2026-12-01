"""Detect advertising and affiliate promotions before RSS stories enter a podcast."""

from __future__ import annotations

import re
from typing import Any


# Strong signals that an RSS item is an ad, coupon page, or affiliate offer.
# Ordinary match previews, odds analysis, product reviews, and business news
# are not rejected just for mentioning betting, brands, or prices.
_PROMOTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "promotion_code",
        re.compile(
            r"\\b(?:promo(?:tional)?|coupon|voucher|referral|discount|bonus)\\s+code\\b"
            r"|\\buse\\s+(?:the\\s+)?(?:promo(?:tional)?\\s+|coupon\\s+|voucher\\s+|referral\\s+|discount\\s+|bonus\\s+)?code\\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sponsored_or_affiliate_content",
        re.compile(
            r"\\b(?:sponsored(?:\\s+(?:content|post|article))?|paid\\s+partnership|"
            r"advertorial|promotional\\s+content|affiliate\\s+(?:content|link|offer)|"
            r"partner\\s+content)\\b",
            re.IGNORECASE,
        ),
    ),
    (
        "sign_up_or_deposit_offer",
        re.compile(
            r"\\b(?:sign[ -]?up\\s+(?:bonus|offer)|welcome\\s+(?:bonus|offer)|"
            r"deposit\\s+(?:bonus|match)|risk[ -]?free\\s+bets?|free\\s+bets?|"
            r"bet\\s+credits|odds\\s+boost)\\b",
            re.IGNORECASE,
        ),
    ),
    (
        "cash_bonus_offer",
        re.compile(
            r"(?:\\b(?:get|claim|receive|unlock|redeem|earn|grab)\\b[^.]{0,55})?"
            r"(?:[$£€]\\s?\\d{1,6}(?:[,.]\\d{1,2})?|\\b\\d{1,6}\\s?(?:USD|GBP|EUR|dollars?)\\b)"
            r"\\s*(?:welcome\\s+|sign[ -]?up\\s+|cash\\s+|free\\s+)?"
            r"(?:bonus|betting\\s+credits?|free\\s+bets?)\\b",
            re.IGNORECASE,
        ),
    ),
    (
        "promotional_call_to_action",
        re.compile(
            r"\\b(?:claim\\s+(?:your\\s+)?offer|join\\s+now|sign\\s+up\\s+today|"
            r"register\\s+now|bet\\s+now|redeem\\s+your\\s+offer)\\b",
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
    text = f"{title}\\n{summary}".strip()

    if not text:
        return None

    for reason, pattern in _PROMOTION_PATTERNS:
        if pattern.search(text):
            return reason

    return None


def is_promotional_story(story: dict[str, Any] | None) -> bool:
    """Whether a story is clearly an ad, coupon, or affiliate promotion."""
    return promotional_story_reason(story) is not None
