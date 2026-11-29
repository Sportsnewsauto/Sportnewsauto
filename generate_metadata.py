
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

from podcast_policy import find_publication_mentions, load_publication_terms
from ai_provider_fallback import (
    generate_cloudflare_workers_ai_content,
    generate_openrouter_content,
    generate_zai_content,
    is_provider_quota_error,
    disable_provider_for_run,
    provider_enabled_for_run,
)

from google import genai
from google.genai import types


ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "output" / "episode"
STORY_FILE = ROOT / "output" / "selected_story.json"
NARRATION_FILE = OUTPUT_DIR / "narration.txt"

MODEL = os.getenv(
    "GEMINI_TEXT_MODEL",
    "gemini-3.5-flash-lite",
)

AI_DISCLOSURE = "contains AI"
MAX_ATTEMPTS = 6


class MetadataContentRejectedError(RuntimeError):
    """A structurally valid metadata response that violates Podcasti content policy."""


def validate_metadata_candidate(metadata, publication_terms=None):
    """Reject a provider's metadata response before the fallback chain returns it."""
    fields = (
        ("title", str(metadata.get("title", ""))),
        ("description", str(metadata.get("description", ""))),
        ("tags", " ".join(str(tag) for tag in metadata.get("tags", []) if isinstance(tag, str))),
    )
    for field_name, field_value in fields:
        if find_publication_mentions(field_value, publication_terms):
            raise MetadataContentRejectedError(
                f"Generated metadata {field_name} contains an external publication or source-feed name."
            )
    return metadata


def is_retryable_error(exc):
    """Identify temporary API, server, timeout, and connection errors."""
    message = f"{type(exc).__name__}: {exc}".upper()

    retryable_terms = [
        "429",
        "500",
        "502",
        "503",
        "504",
        "408",
        "UNAVAILABLE",
        "RESOURCE_EXHAUSTED",
        "INTERNAL SERVER ERROR",
        "BAD GATEWAY",
        "GATEWAY TIMEOUT",
        "DEADLINE_EXCEEDED",
        "TIMEOUT",
        "TIMED OUT",
        "CONNECTION ERROR",
        "CONNECTION RESET",
        "CONNECTION ABORTED",
        "CONNECTION REFUSED",
        "REMOTE PROTOCOL ERROR",
        "SERVER DISCONNECTED",
        "NETWORK ERROR",
        "TEMPORARILY UNAVAILABLE",
        "SERVICE UNAVAILABLE",
    ]

    return any(term in message for term in retryable_terms)


def is_permanent_error(exc):
    """Return True for authentication, permission, and configuration failures."""
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None) or getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)
    try:
        status = int(status) if status is not None else int(code) if code is not None else None
    except (TypeError, ValueError):
        status = None

    message = f"{type(exc).__name__}: {exc} {code or ''}".upper()
    if status in (400, 401, 403, 404, 405, 410, 422):
        return True

    permanent_terms = (
        "PERMISSION_DENIED",
        "PERMISSION DENIED",
        "UNAUTHENTICATED",
        "INVALID API KEY",
        "API KEY NOT VALID",
        "FORBIDDEN",
        "UNAUTHORIZED",
        "MODEL NOT FOUND",
        "INVALID MODEL",
        "UNSUPPORTED MODEL",
    )
    return any(term in message for term in permanent_terms)


def generate_metadata(client, prompt, publication_terms=None):
    """Generate metadata with bounded Groq -> Gemini -> OpenRouter -> Cloudflare -> Z.AI fallback."""
    groq_key = os.getenv("GROQ_API_KEY")
    gemini_key = os.getenv("GEMINI_API_KEY")
    openrouter_key = os.getenv("OPENROUTER_API_KEY")
    cloudflare_token = os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN")
    cloudflare_account_id = os.getenv("CLOUDFLARE_WORKERS_AI_ACCOUNT_ID")
    zai_key = os.getenv("ZAI_API_KEY")
    last_provider_error = None
    required_fields = ("title", "description", "tags")
    provider_configuration = (
        ("groq", "Groq", bool(groq_key)),
        ("gemini", "Gemini", bool(gemini_key and client is not None)),
        ("openrouter", "OpenRouter", bool(openrouter_key)),
        ("cloudflare_ai", "Cloudflare Workers AI", bool(cloudflare_token and cloudflare_account_id)),
        ("zai", "Z.AI", bool(zai_key)),
    )
    configured_providers = [label for key, label, configured in provider_configuration
                             if configured and provider_enabled_for_run(key)]
    skipped_providers = [label for key, label, configured in provider_configuration
                         if configured and not provider_enabled_for_run(key)]
    print(
        "Configured AI providers for metadata: "
        + (" -> ".join(configured_providers) if configured_providers else "none"),
        flush=True,
    )
    if skipped_providers:
        print(
            "Skipped for this generation process after a previous provider failure: "
            + ", ".join(skipped_providers),
            flush=True,
        )

    if groq_key and provider_enabled_for_run("groq"):
        model = os.getenv("GROQ_TEXT_MODEL", "openai/gpt-oss-120b")
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                print(
                    f"Groq metadata attempt {attempt} of {MAX_ATTEMPTS} using {model}...",
                    flush=True,
                )
                response = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.4,
                        "max_completion_tokens": 2500,
                        "response_format": {"type": "json_object"},
                        "reasoning_effort": "low",
                    },
                    timeout=180,
                )
                response.raise_for_status()
                raw = response.json()["choices"][0]["message"]["content"]
                metadata = json.loads(raw)
                if not isinstance(metadata, dict):
                    raise ValueError("Groq returned JSON that is not an object.")
                missing = [field for field in required_fields if field not in metadata]
                if missing:
                    raise ValueError("Groq metadata is missing required fields.")
                validate_metadata_candidate(metadata, publication_terms)
                print(f"Groq metadata generated successfully with {model}.", flush=True)
                return metadata
            except Exception as exc:
                last_provider_error = exc
                if is_provider_quota_error(exc):
                    disable_provider_for_run("groq")
                    print(
                        f"Groq metadata rate/quota limit detected ({type(exc).__name__}); "
                        "skipping remaining Groq retries and switching to Gemini.",
                        file=sys.stderr,
                        flush=True,
                    )
                    break
                if is_permanent_error(exc):
                    disable_provider_for_run("groq")
                    print(
                        "Groq returned a permanent error; moving to the next configured AI provider.",
                        file=sys.stderr,
                        flush=True,
                    )
                    break
                retryable = is_retryable_error(exc) or isinstance(
                    exc, (json.JSONDecodeError, ValueError, KeyError)
                )
                if not retryable or attempt >= MAX_ATTEMPTS:
                    disable_provider_for_run("groq")
                    print(
                        f"Groq metadata unavailable ({type(exc).__name__}); "
                        "moving to the next configured AI provider.",
                        file=sys.stderr,
                        flush=True,
                    )
                    break
                delay = min(60, attempt * 10)
                print(
                    f"Groq metadata temporary failure (attempt {attempt}/{MAX_ATTEMPTS}); "
                    f"retrying in {delay}s.",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(delay)

    if client is not None and gemini_key and provider_enabled_for_run("gemini"):
        print("Falling back to Gemini for episode metadata.", flush=True)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                print(
                    f"Gemini metadata attempt {attempt} of {MAX_ATTEMPTS}...",
                    flush=True,
                )
                response = client.models.generate_content(
                    model=os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite"),
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.4,
                        max_output_tokens=2500,
                        response_mime_type="application/json",
                    ),
                )
                if not response.text:
                    raise ValueError("Gemini returned an empty metadata response.")
                metadata = json.loads(response.text)
                if not isinstance(metadata, dict):
                    raise ValueError("Gemini returned JSON that is not an object.")
                missing = [field for field in required_fields if field not in metadata]
                if missing:
                    raise ValueError("Gemini metadata is missing required fields.")
                validate_metadata_candidate(metadata, publication_terms)
                print("Gemini metadata response received successfully.", flush=True)
                return metadata
            except Exception as exc:
                last_provider_error = exc
                if is_provider_quota_error(exc):
                    disable_provider_for_run("gemini")
                    print(
                        f"Gemini metadata rate/quota limit detected ({type(exc).__name__}); "
                        "switching immediately to OpenRouter.",
                        file=sys.stderr,
                        flush=True,
                    )
                    break
                if is_permanent_error(exc):
                    disable_provider_for_run("gemini")
                    print(
                        "Gemini returned a permanent error; moving to the next configured AI provider.",
                        file=sys.stderr,
                        flush=True,
                    )
                    break
                retryable = is_retryable_error(exc) or isinstance(
                    exc, (json.JSONDecodeError, ValueError, KeyError)
                )
                if not retryable or attempt >= MAX_ATTEMPTS:
                    disable_provider_for_run("gemini")
                    print(
                        f"Gemini metadata unavailable ({type(exc).__name__}); "
                        "moving to the next configured AI provider.",
                        file=sys.stderr,
                        flush=True,
                    )
                    break
                delay = min(60, attempt * 10)
                print(
                    f"Gemini metadata temporary failure (attempt {attempt}/{MAX_ATTEMPTS}); "
                    f"retrying in {delay}s.",
                    file=sys.stderr,
                    flush=True,
                )
                time.sleep(delay)

    if openrouter_key and provider_enabled_for_run("openrouter"):
        try:
            print(
                "Groq and Gemini did not generate metadata. "
                "Trying OpenRouter's free Nemotron fallback.",
                flush=True,
            )
            metadata = generate_openrouter_content(
                prompt,
                openrouter_key,
                temperature=0.4,
                max_tokens=2500,
                required_json_fields=required_fields,
            )
            return validate_metadata_candidate(metadata, publication_terms)
        except Exception as exc:
            disable_provider_for_run("openrouter")
            last_provider_error = exc
            print(
                f"OpenRouter metadata unavailable ({type(exc).__name__}); "
                "moving to Cloudflare Workers AI if configured.",
                file=sys.stderr,
                flush=True,
            )

    if cloudflare_token and cloudflare_account_id and provider_enabled_for_run("cloudflare_ai"):
        try:
            print("Trying Cloudflare Workers AI free GLM-4.7-Flash for metadata.", flush=True)
            metadata = generate_cloudflare_workers_ai_content(
                prompt,
                cloudflare_token,
                cloudflare_account_id,
                temperature=0.4,
                max_tokens=2500,
                required_json_fields=required_fields,
            )
            return validate_metadata_candidate(metadata, publication_terms)
        except Exception as exc:
            disable_provider_for_run("cloudflare_ai")
            last_provider_error = exc
            print(
                f"Cloudflare Workers AI metadata unavailable ({type(exc).__name__}); "
                "moving to Z.AI if configured.",
                file=sys.stderr,
                flush=True,
            )

    if zai_key and provider_enabled_for_run("zai"):
        try:
            print("Trying Z.AI free GLM-4.7-Flash for metadata.", flush=True)
            metadata = generate_zai_content(
                prompt,
                zai_key,
                temperature=0.4,
                max_tokens=2500,
                required_json_fields=required_fields,
            )
            return validate_metadata_candidate(metadata, publication_terms)
        except Exception as exc:
            disable_provider_for_run("zai")
            last_provider_error = exc
            print(f"Z.AI metadata unavailable ({type(exc).__name__}).", file=sys.stderr, flush=True)

    raise RuntimeError(
        "All configured AI providers failed to generate podcast metadata. "
        "Check provider quotas, API keys, and connection status."
    ) from last_provider_error


def main():
    api_key = os.getenv("GEMINI_API_KEY")
    groq_api_key = os.getenv("GROQ_API_KEY")
    openrouter_api_key = os.getenv("OPENROUTER_API_KEY")
    cloudflare_token = os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN")
    cloudflare_account_id = os.getenv("CLOUDFLARE_WORKERS_AI_ACCOUNT_ID")
    zai_key = os.getenv("ZAI_API_KEY")

    if not (
        api_key or groq_api_key or openrouter_api_key
        or (cloudflare_token and cloudflare_account_id) or zai_key
    ):
        raise RuntimeError(
            "Connect and verify at least one AI provider: Groq, Google Gemini, "
            "OpenRouter, Cloudflare Workers AI, or Z.AI."
        )

    if not STORY_FILE.exists():
        raise FileNotFoundError(
            "Selected story not found. Run fetch_news.py first."
        )

    if not NARRATION_FILE.exists():
        raise FileNotFoundError(
            "Narration not found. Generate and validate the script first."
        )

    with STORY_FILE.open("r", encoding="utf-8") as file:
        story = json.load(file)

    narration = NARRATION_FILE.read_text(
        encoding="utf-8"
    ).strip()

    if not narration:
        raise ValueError("The narration file is empty.")

    # Use the beginning and ending of a long episode as context.
    if len(narration) > 18000:
        episode_context = (
            narration[:12000]
            + "\n\n[Middle of episode omitted]\n\n"
            + narration[-6000:]
        )
    else:
        episode_context = narration

    prompt = f"""
You create accurate, engaging podcast episode metadata for ALL podcast
categories, not only news. Adapt the language and search terms to the supplied
podcast category and the actual episode content.

PODCAST IDENTITY
Podcast name: {os.getenv("PODCAST_NAME", "Podcasti")}
Podcast description: {os.getenv("PODCAST_DESCRIPTION", "")}
Category: {os.getenv("PODCAST_CATEGORY", "General")}
Language: {os.getenv("PODCAST_LANGUAGE", "en")}
Country or regional focus, when relevant: {os.getenv("PODCAST_COUNTRY", "")}

EPISODE TOPIC
{story.get("title", "Podcast episode")}

EPISODE NARRATION
{episode_context}

ABSOLUTE EXTERNAL PUBLICATION EXCLUSION
The title, description, and tags must not name or mention ANY external
publication, publisher, media outlet, newspaper, magazine, news agency,
broadcaster, media website, newsletter, journalist, reporter, or third-party
editorial source. This applies to every publication regardless of size,
fame, location, language, or audience. Do not mention source-feed names or
identify where information came from. Never use "according to", "reported
by", "as seen in", "the article says", or other publication attribution.
This rule applies even when a publication name appears in the episode topic
or narration. If a named publication is the subject of the episode, do not
identify it; use generic wording only where that remains clear and accurate.
Do not invent or substitute another source.

ORIGINALITY AND ACCURACY
Create original wording. Do not copy or closely paraphrase headlines,
articles, descriptions, transcripts, or another creator's work. Do not
imitate a specific creator. Use only details supported by the narration and
supplied topic. Do not invent facts, quotations, dates, statistics, or
claims. Do not claim legal copyright clearance or that AI-generated work
is automatically copyright-free.

TITLE
Write one compelling, accurate, search-friendly title under 100 characters.
Match the podcast category and episode subject. Avoid misleading clickbait.
Do not name or refer to any external publication or source.

DESCRIPTION
Begin with this exact lowercase text on its own line:
{AI_DISCLOSURE}

After one blank line, write a useful description of this specific episode.
Explain the subject, important context, key ideas or developments, and why
the topic matters to the intended audience. Use relevant search terms
naturally. Do not invent facts or mention, cite, credit, or identify any
external publication, outlet, publisher, journalist, reporter, website,
newsletter, or media source. End with two to four relevant hashtags.

TAGS
Provide 12 to 20 relevant search tags as separate strings. Include the
episode subject, relevant names, and related topics. Do not include names
of external publications, media outlets, publishers, journalists, reporters,
websites, newsletters, or other sources. Avoid unrelated or repetitive tags.

Return valid JSON only in this exact structure:
{{
  "title": "Your title",
  "description": "Your description",
  "tags": ["tag one", "tag two", "tag three"]
}}
"""

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    client = genai.Client(api_key=api_key) if api_key else None

    print(
        "Generating YouTube title, description, and tags...",
        flush=True,
    )

    publication_terms = load_publication_terms(story=story)
    metadata = generate_metadata(client, prompt, publication_terms=publication_terms)

    title = str(metadata.get("title", "")).strip()
    description = str(metadata.get("description", "")).strip()
    tags = metadata.get("tags", [])

    if not title:
        raise ValueError("No podcast episode title was generated.")

    if len(title) > 100:
        title = title[:97].rstrip() + "..."

    if not description:
        raise ValueError("No podcast episode description was generated.")

    # Enforce the exact disclosure line independently of model formatting.
    description = re.sub(
        r"^\s*contains\s+ai[^\r\n]*(?:\r?\n|$)",
        "",
        description,
        count=1,
        flags=re.IGNORECASE,
    ).strip()
    description = AI_DISCLOSURE + "\n\n" + description

    if not isinstance(tags, list):
        raise ValueError("Generated tags are not in list format.")

    cleaned_tags = []
    seen = set()
    for tag in tags:
        if not isinstance(tag, str):
            continue
        tag = re.sub(r"\s+", " ", tag).strip()
        if not tag:
            continue
        key = tag.casefold()
        if key not in seen:
            seen.add(key)
            cleaned_tags.append(tag)

    if not cleaned_tags:
        raise ValueError("No usable tags were generated.")

    metadata = {"title": title, "description": description, "tags": cleaned_tags}

    # Fail closed before any metadata reaches Spreaker or the episode record.
    publication_terms = load_publication_terms(story=story)
    for field_name, field_value in (
        ("title", title),
        ("description", description),
        ("tags", " ".join(cleaned_tags)),
    ):
        if find_publication_mentions(field_value, publication_terms):
            raise ValueError(
                f"Generated {field_name} contains an external publication or "
                "source-feed name. Episode publishing has been stopped."
            )

    json_path = OUTPUT_DIR / "youtube_metadata.json"
    text_path = OUTPUT_DIR / "youtube_metadata.txt"

    json_path.write_text(
        json.dumps(
            metadata,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    text_content = (
        "YOUTUBE TITLE\n"
        + title
        + "\n\nYOUTUBE DESCRIPTION\n"
        + description
        + "\n\nYOUTUBE TAGS\n"
        + ", ".join(cleaned_tags)
        + "\n"
    )

    text_path.write_text(
        text_content,
        encoding="utf-8",
    )

    print("", flush=True)
    print("YOUTUBE METADATA COMPLETE", flush=True)
    print(f"Title: {title}", flush=True)
    print(f"Tags generated: {len(cleaned_tags)}", flush=True)
    print(f"Text file: {text_path}", flush=True)
    print(f"JSON file: {json_path}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(
            f"ERROR: {type(exc).__name__}: {exc}",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)
