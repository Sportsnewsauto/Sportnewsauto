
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
    generate_nvidia_nim_content,
    is_provider_quota_error,
    disable_provider_for_run,
    provider_enabled_for_run,
    parse_gemini_api_keys,
    generate_gemini_content,
)
from local_model_fallback import LOCAL_PROVIDER_MODELS, generate_local_model_content, local_model_providers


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
MAX_METADATA_CONTENT_REPAIR_ATTEMPTS = 2

TITLE_STYLE_GUIDANCE = """
Write an original, high-click-through editorial headline that makes a listener curious
without misleading them. Lead with the strongest verified hook: a consequential
decision, conflict, surprising development, human stake, or clear unanswered
question. Use specific, active language and a distinctive angle drawn from this
episode—not a generic topic label or a list of broad subjects.

Do not merely repeat or lightly reword the source headline. Avoid bland formulas
such as "Team: Topic One, Topic Two, and Topic Three", "Sports, Politics, and...",
"A look at...", "A closer look at...", or "What you need to know". Do not add a
colon subtitle just to list topics. Prefer a crisp, natural headline with a strong
hook; use curiosity, tension, and vivid verbs where the facts support them.

Keep every implication factual and supported by the narration. Never manufacture
controversy, motives, consequences, quotes, urgency, or stakes. No bait-and-switch,
empty hype, or exaggerated claims. Keep it under 100 characters, ideally around
55–85 characters, and do not sacrifice clarity for keyword stuffing.
"""


class MetadataContentRejectedError(RuntimeError):
    """A structurally valid metadata response that violates Podcasti content policy."""


def metadata_error_summary(exc, limit=400):
    """Return a bounded provider/validation error without exposing request headers."""
    detail = " ".join(str(exc).split())
    if len(detail) > limit:
        detail = detail[: limit - 3] + "..."
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


from podcast_description import ensure_podcast_name_reference


def validate_metadata_candidate(metadata, publication_terms=None):
    """Validate shape and Podcasti content policy before accepting provider output."""
    if not isinstance(metadata, dict):
        raise MetadataContentRejectedError("Metadata response is not a JSON object.")

    for field_name in ("title", "description"):
        value = metadata.get(field_name)
        if not isinstance(value, str) or not value.strip():
            raise MetadataContentRejectedError(
                f"Generated metadata {field_name} is missing or empty."
            )

    tags = metadata.get("tags")
    if not isinstance(tags, list) or not any(
        isinstance(tag, str) and tag.strip() for tag in tags
    ):
        raise MetadataContentRejectedError(
            "Generated metadata tags are missing or unusable."
        )

    fields = (
        ("title", metadata["title"]),
        ("description", metadata["description"]),
        ("tags", " ".join(tag for tag in tags if isinstance(tag, str))),
    )
    for field_name, field_value in fields:
        matches = find_publication_mentions(field_value, publication_terms)
        if matches:
            raise MetadataContentRejectedError(
                f"Generated metadata {field_name} contains an external publication or "
                f"source-feed name; matched term(s): {', '.join(matches)}."
            )
    return metadata


def parse_metadata_json(raw, provider_name):
    """Parse one provider response into the exact metadata object Podcasti needs."""
    try:
        metadata = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise MetadataContentRejectedError(
            f"{provider_name} did not return valid metadata JSON."
        ) from None

    if not isinstance(metadata, dict):
        raise MetadataContentRejectedError(
            f"{provider_name} metadata response is not a JSON object."
        )

    missing = [field for field in ("title", "description", "tags") if field not in metadata]
    if missing:
        raise MetadataContentRejectedError(
            f"{provider_name} metadata is missing required fields."
        )
    return metadata


def metadata_correction_prompt(prompt, error, provider_name):
    """Ask the same provider to repair metadata without changing episode facts."""
    reason = str(error).strip() or "The previous metadata response failed validation."
    return (
        prompt
        + "\n\nMETADATA CORRECTION REQUIRED\n"
        + f"Your previous {provider_name} response was rejected: {reason}\n"
        + "Generate a corrected title, description, and tags. Preserve the supplied "
        "episode facts and podcast identity. Follow every instruction in the original "
        "prompt, especially the prohibition on all external publication and source "
        "names. Return one valid JSON object only with title, description, and tags. "
        "Do not explain the correction or add unsupported facts."
    )


def generate_validated_metadata_with_repair(
    provider_name,
    generate_response,
    prompt,
    publication_terms=None,
):
    """Retry a rejected metadata response once with a focused correction prompt."""
    current_prompt = prompt
    last_error = None
    for attempt in range(1, MAX_METADATA_CONTENT_REPAIR_ATTEMPTS + 1):
        try:
            candidate = generate_response(current_prompt)
            if isinstance(candidate, str):
                candidate = parse_metadata_json(candidate, provider_name)
            return validate_metadata_candidate(candidate, publication_terms)
        except MetadataContentRejectedError as exc:
            last_error = exc
            if attempt >= MAX_METADATA_CONTENT_REPAIR_ATTEMPTS:
                raise
            print(
                f"{provider_name} metadata failed validation ({metadata_error_summary(exc)}); "
                "retrying the same provider with a focused correction prompt.",
                file=sys.stderr,
                flush=True,
            )
            current_prompt = metadata_correction_prompt(
                prompt, exc, provider_name
            )
    raise last_error or MetadataContentRejectedError(
        f"{provider_name} could not produce valid metadata."
    )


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
    """Generate metadata with hosted NVIDIA and local Qwen/Gemma fallbacks."""
    groq_key = os.getenv("GROQ_API_KEY")
    gemini_keys = parse_gemini_api_keys(
        os.getenv("GEMINI_API_KEY"),
        os.getenv("GEMINI_API_KEYS"),
    )
    openrouter_key = os.getenv("OPENROUTER_API_KEY")
    cloudflare_token = os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN")
    cloudflare_account_id = os.getenv("CLOUDFLARE_WORKERS_AI_ACCOUNT_ID")
    zai_key = os.getenv("ZAI_API_KEY")
    nvidia_nim_key = os.getenv("NVIDIA_NIM_API_KEY")
    local_providers = local_model_providers("generation")
    last_provider_error = None
    required_fields = ("title", "description", "tags")
    provider_configuration = (
        ("groq", "Groq", bool(groq_key)),
        ("gemini", "Gemini", bool(gemini_keys)),
        ("openrouter", "OpenRouter", bool(openrouter_key)),
        ("cloudflare_ai", "Cloudflare Workers AI", bool(cloudflare_token and cloudflare_account_id)),
        ("zai", "Z.AI", bool(zai_key)),
        ("nvidia_nim", "NVIDIA NIM", bool(nvidia_nim_key)),
        *tuple((provider, LOCAL_PROVIDER_MODELS[provider]["label"], True) for provider in local_providers),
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
        current_prompt = prompt
        content_repair_attempts = 0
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
                        "messages": [{"role": "user", "content": current_prompt}],
                        "temperature": 0.4,
                        "max_completion_tokens": 2500,
                        "response_format": {"type": "json_object"},
                        "reasoning_effort": "low",
                    },
                    timeout=180,
                )
                response.raise_for_status()
                raw = response.json()["choices"][0]["message"]["content"]
                metadata = parse_metadata_json(raw, "Groq")
                validate_metadata_candidate(metadata, publication_terms)
                print(f"Groq metadata generated successfully with {model}.", flush=True)
                return metadata
            except MetadataContentRejectedError as exc:
                last_provider_error = exc
                if content_repair_attempts < MAX_METADATA_CONTENT_REPAIR_ATTEMPTS - 1:
                    content_repair_attempts += 1
                    current_prompt = metadata_correction_prompt(prompt, exc, "Groq")
                    print(
                        f"Groq metadata failed content validation ({metadata_error_summary(exc)}); "
                        "retrying with a focused correction prompt.",
                        file=sys.stderr,
                        flush=True,
                    )
                    continue
                disable_provider_for_run("groq")
                print(
                    "Groq metadata remained invalid after a correction attempt; moving to Gemini.",
                    file=sys.stderr,
                    flush=True,
                )
                break
            except Exception as exc:
                last_provider_error = exc
                if is_provider_quota_error(exc):
                    disable_provider_for_run("groq")
                    print(
                        f"Groq metadata rate/quota limit detected ({metadata_error_summary(exc)}); "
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
                        f"Groq metadata unavailable ({metadata_error_summary(exc)}); "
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

    if gemini_keys and provider_enabled_for_run("gemini"):
        print(f"Trying Gemini metadata with {len(gemini_keys)} saved key(s).", flush=True)
        for key_number, api_key in enumerate(gemini_keys, start=1):
            try:
                metadata = generate_validated_metadata_with_repair(
                    f"Gemini key slot {key_number}",
                    lambda current_prompt, saved_key=api_key, slot=key_number: parse_metadata_json(
                        generate_gemini_content(
                            current_prompt,
                            [saved_key],
                            model=os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite"),
                            temperature=0.4,
                            max_output_tokens=2500,
                            response_mime_type="application/json",
                            max_attempts_per_key=2,
                            key_number_offset=slot - 1,
                        ).text,
                        "Gemini",
                    ),
                    prompt,
                    publication_terms,
                )
                print(
                    f"Gemini metadata generated successfully using saved key slot {key_number}.",
                    flush=True,
                )
                return metadata
            except Exception as exc:
                last_provider_error = exc
                print(
                    f"Gemini key slot {key_number} could not produce acceptable metadata "
                    f"({metadata_error_summary(exc)}); trying the next saved Gemini key.",
                    file=sys.stderr,
                    flush=True,
                )
        disable_provider_for_run("gemini")
        print(
            "All saved Gemini keys were tried for metadata; moving to OpenRouter.",
            file=sys.stderr,
            flush=True,
        )

    if openrouter_key and provider_enabled_for_run("openrouter"):
        try:
            print(
                "Trying OpenRouter's dynamic free-model router for metadata.",
                flush=True,
            )
            metadata = generate_validated_metadata_with_repair(
                "OpenRouter",
                lambda current_prompt: generate_openrouter_content(
                    current_prompt,
                    openrouter_key,
                    temperature=0.4,
                    max_tokens=2500,
                    required_json_fields=required_fields,
                ),
                prompt,
                publication_terms,
            )
            return metadata
        except Exception as exc:
            disable_provider_for_run("openrouter")
            last_provider_error = exc
            print(
                f"OpenRouter metadata unavailable ({metadata_error_summary(exc)}); "
                "moving to Cloudflare Workers AI if configured.",
                file=sys.stderr,
                flush=True,
            )

    if cloudflare_token and cloudflare_account_id and provider_enabled_for_run("cloudflare_ai"):
        try:
            print("Trying Cloudflare Workers AI Gemma 4 26B A4B for metadata.", flush=True)
            metadata = generate_validated_metadata_with_repair(
                "Cloudflare Workers AI",
                lambda current_prompt: generate_cloudflare_workers_ai_content(
                    current_prompt,
                    cloudflare_token,
                    cloudflare_account_id,
                    temperature=0.4,
                    max_tokens=2500,
                    required_json_fields=required_fields,
                ),
                prompt,
                publication_terms,
            )
            return metadata
        except Exception as exc:
            disable_provider_for_run("cloudflare_ai")
            last_provider_error = exc
            print(
                f"Cloudflare Workers AI metadata unavailable ({metadata_error_summary(exc)}); "
                "moving to Z.AI if configured.",
                file=sys.stderr,
                flush=True,
            )

    if zai_key and provider_enabled_for_run("zai"):
        try:
            print("Trying Z.AI free GLM-4.7-Flash for metadata.", flush=True)
            metadata = generate_validated_metadata_with_repair(
                "Z.AI",
                lambda current_prompt: generate_zai_content(
                    current_prompt,
                    zai_key,
                    temperature=0.4,
                    max_tokens=2500,
                    required_json_fields=required_fields,
                ),
                prompt,
                publication_terms,
            )
            return metadata
        except Exception as exc:
            disable_provider_for_run("zai")
            last_provider_error = exc
            print(
                f"Z.AI metadata unavailable ({metadata_error_summary(exc)}).",
                file=sys.stderr,
                flush=True,
            )

    if nvidia_nim_key and provider_enabled_for_run("nvidia_nim"):
        try:
            print("Trying NVIDIA NIM's free open-weight model for metadata.", flush=True)
            metadata = generate_validated_metadata_with_repair(
                "NVIDIA NIM",
                lambda current_prompt: parse_metadata_json(
                    generate_nvidia_nim_content(
                        current_prompt,
                        nvidia_nim_key,
                        temperature=0.4,
                        max_tokens=2500,
                        required_json_fields=required_fields,
                    ).text,
                    "NVIDIA NIM",
                ),
                prompt,
                publication_terms,
            )
            return metadata
        except Exception as exc:
            disable_provider_for_run("nvidia_nim")
            last_provider_error = exc
            print(
                f"NVIDIA NIM metadata unavailable ({metadata_error_summary(exc)}); moving to local models.",
                file=sys.stderr,
                flush=True,
            )

    for local_provider in local_providers:
        if not provider_enabled_for_run(local_provider):
            continue
        label = LOCAL_PROVIDER_MODELS[local_provider]["label"]
        try:
            print(f"Trying {label} locally for episode metadata.", flush=True)
            metadata = generate_validated_metadata_with_repair(
                label,
                lambda current_prompt, provider=local_provider: parse_metadata_json(
                    generate_local_model_content(
                        current_prompt,
                        provider,
                        temperature=0.35,
                        max_tokens=2500,
                    ).text,
                    label,
                ),
                prompt,
                publication_terms,
            )
            print(f"{label} generated and passed metadata validation.", flush=True)
            return metadata
        except Exception as exc:
            disable_provider_for_run(local_provider)
            last_provider_error = exc
            print(
                f"{label} metadata unavailable ({metadata_error_summary(exc)}); trying the next local model.",
                file=sys.stderr,
                flush=True,
            )

    last_error_detail = (
        f" Last provider error: {metadata_error_summary(last_provider_error)}."
        if last_provider_error is not None
        else ""
    )
    raise RuntimeError(
        "All configured AI providers failed to generate podcast metadata. "
        "Check provider quotas, API keys, and connection status."
        + last_error_detail
    ) from last_provider_error


def main():
    gemini_keys = parse_gemini_api_keys(
        os.getenv("GEMINI_API_KEY"),
        os.getenv("GEMINI_API_KEYS"),
    )
    groq_api_key = os.getenv("GROQ_API_KEY")
    openrouter_api_key = os.getenv("OPENROUTER_API_KEY")
    cloudflare_token = os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN")
    cloudflare_account_id = os.getenv("CLOUDFLARE_WORKERS_AI_ACCOUNT_ID")
    zai_key = os.getenv("ZAI_API_KEY")

    if not (
        gemini_keys or groq_api_key or openrouter_api_key
        or (cloudflare_token and cloudflare_account_id) or zai_key
        or os.getenv("NVIDIA_NIM_API_KEY")
        or local_model_providers("generation")
    ):
        raise RuntimeError(
            "Connect and verify at least one AI provider: Groq, Google Gemini, "
            "OpenRouter, Cloudflare Workers AI, Z.AI, NVIDIA NIM, or local Qwen/Gemma models."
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

    podcast_name = " ".join(str(os.getenv("PODCAST_NAME", "Podcasti")).split()) or "Podcasti"
    editorial_instructions = str(os.getenv("PODCASTI_EDITORIAL_INSTRUCTIONS") or "").strip()[:4000]
    editorial_guidance = editorial_instructions or "No additional workspace-specific editorial preferences have been saved."

    prompt = f"""
You create accurate, engaging podcast episode metadata for ALL podcast
categories, not only news. Adapt the language and search terms to the supplied
podcast category and the actual episode content.

PODCAST IDENTITY
Podcast name: {podcast_name}
Podcast description: {os.getenv("PODCAST_DESCRIPTION", "")}
Category: {os.getenv("PODCAST_CATEGORY", "General")}
Language: {os.getenv("PODCAST_LANGUAGE", "en")}
News coverage region, when relevant: {os.getenv("PODCAST_COVERAGE_REGION", "global")}

WORKSPACE-SPECIFIC EDITORIAL INSTRUCTIONS
{editorial_guidance}
Apply these preferences only to this workspace's title, description and tags.
Never invent claims or override platform accuracy and safety requirements.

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
{TITLE_STYLE_GUIDANCE}
Do not name or refer to any external publication or source.

DESCRIPTION
Begin with this exact lowercase text on its own line:
{AI_DISCLOSURE}

After one blank line, the first sentence MUST begin with this exact show
reference: "On {podcast_name}, ...". Use the podcast name exactly as written,
including its capitalization and spacing. This is the workspace's official
show name, not a placeholder. Never write "my podcast", "our podcast",
"this podcast", "the podcast", "my show", or "this show" as a substitute.
Write a useful description of this specific episode.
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

    client = None  # Gemini clients are created per key by the shared rotation helper.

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

    # Remove any model-supplied disclosure before branding and formatting.
    # Then enforce the official workspace show name in the opening description.
    description = re.sub(
        r"^\s*contains\s+ai[^\r\n]*(?:\r?\n|$)",
        "",
        description,
        count=1,
        flags=re.IGNORECASE,
    ).strip()
    podcast_name = " ".join(str(os.getenv("PODCAST_NAME", "Podcasti")).split()) or "Podcasti"
    description = ensure_podcast_name_reference(description, podcast_name)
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
