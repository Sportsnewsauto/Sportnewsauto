"""Deterministic podcast-show-name branding for generated descriptions."""
from __future__ import annotations

import re


def ensure_podcast_name_reference(description: str, podcast_name: str) -> str:
    """Replace generic self-references and ensure the exact show name leads.

    The function operates only on the generated description body; callers add
    the mandatory AI disclosure line separately.
    """
    text = re.sub(r"\\s+", " ", str(description or "")).strip()
    name = re.sub(r"\\s+", " ", str(podcast_name or "")).strip() or "Podcasti"
    if not text:
        return f"On {name}, we explore this episode's subject and why it matters."

    patterns = (
        r"\\b(in this episode of|in today's episode of)\\s+(?:my|our|the|this)\\s+(?:podcast|show)\\b",
        r"\\b(welcome(?: back)? to)\\s+(?:my|our|the|this)\\s+(?:podcast|show)\\b",
        r"\\b(on|in)\\s+(?:my|our|the|this)\\s+(?:podcast|show)\\b",
        r"\\b(?:my|our)\\s+(?:podcast|show)\\b",
        r"\\bthis\\s+(?:podcast|show)\\b",
    )
    for pattern in patterns:
        text = re.sub(
            pattern,
            lambda match: (
                f"{match.group(1)} {name}" if match.lastindex else name
            ),
            text,
            flags=re.IGNORECASE,
        )

    first_sentence = re.split(r"(?<=[.!?])\\s+", text, maxsplit=1)[0]
    if name.casefold() not in first_sentence.casefold():
        text = f"On {name}, we explore this episode's subject and why it matters. {text}"
    return text
