#!/usr/bin/env python3
"""Generate text-safe podcast covers and review their visible text before audio creation."""
from __future__ import annotations

import base64
import difflib
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

try:
    import pytesseract
    from pytesseract import Output as TesseractOutput
except ImportError:  # The deterministic local-art fallback remains available.
    pytesseract = None
    TesseractOutput = None

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "output" / "episode"
METADATA_FILE = OUTPUT_DIR / "youtube_metadata.json"
NARRATION_FILE = OUTPUT_DIR / "narration.txt"
STORY_FILE = ROOT / "output" / "selected_story.json"
THUMBNAIL_FILE = OUTPUT_DIR / "thumbnail.jpg"
MODEL = "@cf/black-forest-labs/flux-1-schnell"
SIZE = 1400
MAX_BYTES = 5 * 1024 * 1024
MAX_BACKGROUND_REJECTIONS = 3
PALETTES = [
    ((10, 20, 42), (17, 82, 104), (255, 185, 90)),
    ((22, 17, 47), (77, 48, 112), (255, 177, 104)),
    ((8, 35, 40), (18, 106, 100), (255, 203, 104)),
    ((35, 20, 28), (120, 48, 58), (255, 190, 113)),
    ((18, 26, 51), (55, 75, 133), (123, 207, 211)),
]


def _normalized_words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", str(value).casefold())


def build_image_prompt(title: str, category: str, rejection_feedback: str = "") -> str:
    title = " ".join(str(title).split())[:240]
    category = " ".join(str(category).split())[:80] or "General"
    prompt = (
        "Create a wholly original, premium editorial illustration for a professional podcast cover. "
        "Square 1:1 composition, cinematic lighting, realistic materials, crisp detail, elegant color "
        "grading, one strong focal subject and a clear visual story. Treat the episode title and category "
        "only as a factual topic brief; never render either one as lettering. "
        f"Topic brief: {title}. Podcast category: {category}. "
        "Create a new scene from scratch using generic visual symbols and an original arrangement of "
        "objects, shapes, setting, perspective and lighting. The main subject must stay in the upper "
        "60 percent of the image. Keep the entire lower 40 percent as an empty, clean, dark, smooth "
        "background with no objects, faces, patterns, signs or markings; this area is reserved for a "
        "separate title panel added after image generation. "
        "STRICT VISUAL EXCLUSIONS: absolutely no text, no letters, no numbers, no words, no glyphs, "
        "no pseudo-writing, no fake writing, no decorative marks that resemble writing, no captions, "
        "no headlines, no typography, no signs, no labels, no screens, no jerseys, no banners, no posters, "
        "no book covers, no album covers, no packaging, no logos, no emblems, no team marks, no trademarks, "
        "no watermarks, no signatures, no UI, no borders, no collages or embedded graphic layouts. "
        "COPYRIGHT-SAFE ART DIRECTION: create an independent concept, not a recreation or close variation "
        "of any existing image, photograph, illustration, poster, advertisement, film frame, game art, "
        "comic, character, mascot, product design or distinctive composition. Do not imitate or reference "
        "the style of any named or living artist, photographer, studio, creator or brand. Do not depict "
        "recognizable celebrities, public figures, fictional characters or identifiable private people. "
        "Use non-identifiable silhouettes only when a human figure is essential. Avoid recognizable "
        "trademarks, uniforms, signature costumes and branded objects. No source image is supplied or "
        "authorized. The result must be a fresh, standalone visual interpretation of the topic."
    )
    if rejection_feedback.strip():
        prompt += (
            "\n\nQUALITY REVIEW CORRECTION: The previous generated background was rejected because "
            f"{rejection_feedback.strip()[:600]}. Create a substantially different visual arrangement. "
            "Remove every sign, label, logo-like mark, letter-like shape, number-like shape and pseudo-word. "
            "Do not try to solve the issue by adding more objects or detail."
        )
    return prompt


def _load_font(size: int, bold: bool = False):
    names = (["DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"] if bold
             else ["DejaVuSans.ttf", "LiberationSans-Regular.ttf"])
    roots = [Path("/usr/share/fonts/truetype/dejavu"), Path("/usr/share/fonts/truetype/liberation2")]
    for root in roots:
        for name in names:
            path = root / name
            if path.exists():
                try:
                    return ImageFont.truetype(str(path), size)
                except OSError:
                    pass
    return ImageFont.load_default()


def generate_cloudflare_background(
    title: str,
    category: str,
    token: str,
    account_id: str,
    rejection_feedback: str = "",
) -> Image.Image:
    if not token.strip() or not account_id.strip():
        raise ValueError("Cloudflare Workers AI image credentials are not configured.")
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id.strip()}/ai/run/{MODEL}"
    response = requests.post(
        url,
        headers={"Authorization": f"Bearer {token.strip()}", "Content-Type": "application/json"},
        json={"prompt": build_image_prompt(title, category, rejection_feedback), "steps": 4},
        timeout=(20, 180),
    )
    response.raise_for_status()
    try:
        payload = response.json()
        result = payload.get("result", payload) if isinstance(payload, dict) else {}
        encoded = result.get("image") if isinstance(result, dict) else None
        if not isinstance(encoded, str) or not encoded:
            raise ValueError("Cloudflare did not return an image.")
        raw = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            return image.convert("RGB")
    except Exception as exc:
        raise ValueError("Cloudflare returned an invalid image payload.") from exc


def create_local_fallback_background(title: str) -> Image.Image:
    """Create deterministic artwork with no generative text or third-party imagery."""
    digest = hashlib.sha256(title.encode("utf-8", errors="replace")).digest()
    base, secondary, accent = PALETTES[digest[0] % len(PALETTES)]
    image = Image.new("RGB", (SIZE, SIZE), base)
    draw = ImageDraw.Draw(image, "RGBA")
    x, y, radius = 820 + digest[1] % 160, 480 + digest[2] % 180, 390 + digest[3] % 100
    draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=(*secondary, 220))
    draw.ellipse((x-radius//2, y-radius//2, x+radius//2, y+radius//2), outline=(*accent, 220), width=10)
    draw.arc((80, 90, 1280, 1280), 190, 345, fill=(*accent, 210), width=13)
    for index in range(7):
        xx = 80 + index * 190
        draw.line((xx, 0, xx + 520, SIZE), fill=(255, 255, 255, 18), width=3)
    return image


def _wrap_title(draw: ImageDraw.ImageDraw, title: str, font, width: int) -> list[str]:
    """Wrap the full title; never drop words or add an ellipsis."""
    lines: list[str] = []
    current = ""
    for word in " ".join(title.split()).split():
        candidate = f"{current} {word}".strip()
        box = draw.textbbox((0, 0), candidate, font=font)
        if current and box[2] - box[0] > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return lines


def _title_layout(draw: ImageDraw.ImageDraw, title: str):
    available_height = 455
    for font_size in range(76, 31, -4):
        font = _load_font(font_size, True)
        lines = _wrap_title(draw, title, font, 1200)
        line_heights = [
            max(1, draw.textbbox((0, 0), line, font=font, stroke_width=2)[3]
                - draw.textbbox((0, 0), line, font=font, stroke_width=2)[1])
            for line in lines
        ]
        line_gap = max(8, int(font_size * 0.18))
        total_height = sum(line_heights) + line_gap * max(0, len(lines) - 1)
        if lines and total_height <= available_height:
            return font, lines, line_heights, line_gap
    # The title is bounded to 240 characters by metadata validation. This is a
    # final fit fallback; it still preserves every word.
    font = _load_font(32, True)
    lines = _wrap_title(draw, title, font, 1200)
    line_heights = [
        max(1, draw.textbbox((0, 0), line, font=font, stroke_width=2)[3]
            - draw.textbbox((0, 0), line, font=font, stroke_width=2)[1])
        for line in lines
    ]
    line_gap = 6
    if sum(line_heights) + line_gap * max(0, len(lines) - 1) > available_height:
        raise ValueError("The complete episode title cannot fit safely on the thumbnail.")
    return font, lines, line_heights, line_gap


def compose_cover(background: Image.Image, title: str, category: str) -> Image.Image:
    image = ImageOps.fit(background.convert("RGB"), (SIZE, SIZE), method=Image.Resampling.LANCZOS).convert("RGBA")

    # The generated artwork is darkened then completely hidden in the title zone.
    # Only text drawn below comes from the proofread metadata string.
    shade = Image.new("RGBA", image.size, (0, 0, 0, 0))
    shade_draw = ImageDraw.Draw(shade)
    for y in range(720, 880):
        progress = (y - 720) / 160
        alpha = int(255 * progress)
        shade_draw.line((0, y, SIZE, y), fill=(4, 9, 19, alpha))
    shade_draw.rectangle((0, 880, SIZE, SIZE), fill=(4, 9, 19, 255))
    image = Image.alpha_composite(image, shade)

    draw = ImageDraw.Draw(image)
    font, lines, line_heights, line_gap = _title_layout(draw, title)
    total_height = sum(line_heights) + line_gap * max(0, len(lines) - 1)
    y = 900 + max(0, (455 - total_height) // 2)
    for line, line_height in zip(lines, line_heights):
        draw.text((96, y), line, font=font, fill="white", stroke_width=2, stroke_fill=(0, 0, 0, 150))
        y += line_height + line_gap
    draw.rounded_rectangle((96, 870, 330, 880), radius=5, fill=(255, 193, 111, 255))
    return image.convert("RGB")


def is_ocr_available() -> bool:
    return pytesseract is not None and TesseractOutput is not None and shutil.which("tesseract") is not None


def inspect_background_for_text(image: Image.Image) -> dict[str, Any]:
    """Reject generated backgrounds containing readable text or pseudo-labels."""
    if not is_ocr_available():
        return {"available": False, "has_text": False, "words": []}
    crop = image.convert("RGB").crop((0, 0, image.width, int(image.height * 0.68)))
    scale = 2 if crop.width < 1800 else 1
    if scale > 1:
        crop = crop.resize((crop.width * scale, crop.height * scale), Image.Resampling.LANCZOS)
    data = pytesseract.image_to_data(
        crop,
        output_type=TesseractOutput.DICT,
        config="--psm 11",
    )
    found: list[dict[str, Any]] = []
    for raw_word, raw_conf in zip(data.get("text", []), data.get("conf", [])):
        word = re.sub(r"[^A-Za-z0-9]", "", str(raw_word))
        try:
            confidence = float(raw_conf)
        except (TypeError, ValueError):
            confidence = -1
        if len(word) >= 3 and confidence >= 48:
            found.append({"word": word[:32], "confidence": round(confidence, 1)})
    return {"available": True, "has_text": bool(found), "words": found[:12]}


def _extract_json_object(raw: str) -> dict[str, Any]:
    text = str(raw or "").strip()
    text = re.sub(r"\A\`\`\`(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*\`\`\`\s*\Z", "", text)
    first, last = text.find("{"), text.rfind("}")
    if first >= 0 and last > first:
        text = text[first:last + 1]
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("The title proofreader did not return a JSON object.")
    return parsed


def _safe_spelling_correction(original: str, candidate: str) -> bool:
    original_words = _normalized_words(original)
    candidate_words = _normalized_words(candidate)
    if not candidate.strip() or len(candidate) > 240 or len(candidate_words) != len(original_words):
        return False
    if not original_words:
        return False
    changed = 0
    for before, after in zip(original_words, candidate_words):
        if before == after:
            continue
        changed += 1
        if difflib.SequenceMatcher(a=before, b=after).ratio() < 0.72:
            return False
    # The spelling agent may correct words, not rewrite the headline.
    return changed <= max(2, len(original_words) // 5)


def _proofreader_prompt(title: str, context: str, previous_issue: str = "") -> str:
    return f"""
You are Podcasti's strict thumbnail-title spelling and proofreading agent.

Check the exact title that will be rendered onto the podcast thumbnail. Detect spelling mistakes, obvious typos, accidental duplicated words and broken grammar. The title must remain truthful to the supplied episode context.

TITLE TO CHECK:
{title}

EPISODE CONTEXT (for spelling of names and specialist terms only):
{context[:3500]}

Rules:
- Correct only clear spelling/typing errors and unmistakable grammar mistakes.
- Do not rewrite, embellish, shorten, expand, sensationalize or SEO-optimize the title.
- Preserve proper names, technical terms, brands and unusual words when the context does not prove they are misspelled.
- Never invent or substitute a name, fact, statistic or claim.
- Keep the same wording and word order wherever possible.
- If you are uncertain about a word, retain it and explain the uncertainty instead of guessing.
- The returned title is drawn directly into the final image. It must contain the complete corrected title.
{("Previous reviewer feedback: " + previous_issue) if previous_issue else ""}

Return exactly one JSON object:
{{"approved": true, "corrected_title": "the full title", "issues": []}}

Set approved to true only when the returned corrected_title has no remaining clear spelling or grammar errors. If you find an error, return the corrected_title and set approved to false so it can be corrected and reviewed again. Do not return markdown.
""".strip()


def _call_title_proofreader(
    prompt: str,
    excluded_providers: set[str] | None = None,
) -> tuple[str, str]:
    """Use this workspace's text credentials, skipping providers that rejected the last revision."""
    excluded = excluded_providers or set()
    gemini_keys = []
    for raw in (os.getenv("GEMINI_API_KEYS", ""), os.getenv("GEMINI_API_KEY", "")):
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            parsed = None
        values = parsed if isinstance(parsed, list) else (
            parsed.get("api_keys", []) if isinstance(parsed, dict) else [raw]
        )
        if isinstance(values, list):
            for key in values:
                if isinstance(key, str) and key.strip() and key.strip() not in gemini_keys:
                    gemini_keys.append(key.strip())

    model = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite")
    errors: list[str] = []
    if gemini_keys and "gemini" not in excluded:
        try:
            from ai_provider_fallback import generate_gemini_content
            result = generate_gemini_content(
                prompt, gemini_keys, model=model, temperature=0.0,
                max_output_tokens=700, response_mime_type="application/json",
                max_attempts_per_key=1,
            )
            return result.text, "gemini"
        except Exception as exc:
            errors.append(f"Gemini {type(exc).__name__}")

    cloudflare_token = os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN", "")
    cloudflare_account = os.getenv("CLOUDFLARE_WORKERS_AI_ACCOUNT_ID", "")
    if cloudflare_token and cloudflare_account and "cloudflare_workers_ai" not in excluded:
        try:
            from ai_provider_fallback import generate_cloudflare_workers_ai_content
            result = generate_cloudflare_workers_ai_content(
                prompt, cloudflare_token, cloudflare_account,
                temperature=0.0, max_tokens=700,
            )
            return result.text, "cloudflare_workers_ai"
        except Exception as exc:
            errors.append(f"Cloudflare {type(exc).__name__}")

    openrouter_key = os.getenv("OPENROUTER_API_KEY", "")
    if openrouter_key and "openrouter" not in excluded:
        try:
            from ai_provider_fallback import generate_openrouter_content
            result = generate_openrouter_content(
                prompt, openrouter_key, temperature=0.0, max_tokens=700,
            )
            return result.text, "openrouter"
        except Exception as exc:
            errors.append(f"OpenRouter {type(exc).__name__}")

    zai_key = os.getenv("ZAI_API_KEY", "")
    if zai_key and "zai" not in excluded:
        try:
            from ai_provider_fallback import generate_zai_content
            result = generate_zai_content(
                prompt, zai_key, temperature=0.0, max_tokens=700,
            )
            return result.text, "zai"
        except Exception as exc:
            errors.append(f"Z.AI {type(exc).__name__}")

    groq_key = os.getenv("GROQ_API_KEY", "")
    if groq_key and "groq" not in excluded:
        try:
            response = requests.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                json={
                    "model": os.getenv("GROQ_TEXT_MODEL", "openai/gpt-oss-120b"),
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.0,
                    "max_completion_tokens": 700,
                    "response_format": {"type": "json_object"},
                },
                timeout=90,
            )
            response.raise_for_status()
            raw = response.json()["choices"][0]["message"]["content"]
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError("Groq returned an empty response.")
            return raw, "groq"
        except Exception as exc:
            errors.append(f"Groq {type(exc).__name__}")

    raise RuntimeError(
        "No unused text proofreading provider returned a response: "
        + ", ".join(errors or sorted(excluded) or ["no verified provider key"])
    )


def proofread_title(title: str, context: str, *, enabled: bool = True) -> tuple[str, dict[str, Any]]:
    """Repair and re-review rejected titles until an AI reviewer approves the exact text."""
    original = " ".join(str(title).split())[:240]
    if not enabled:
        return original, {"status": "disabled", "attempts": 0, "issues": []}

    configured = any((
        os.getenv("GEMINI_API_KEY"),
        os.getenv("GEMINI_API_KEYS"),
        os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN"),
        os.getenv("OPENROUTER_API_KEY"),
        os.getenv("ZAI_API_KEY"),
        os.getenv("GROQ_API_KEY"),
    ))
    if not configured:
        return original, {
            "status": "unavailable_no_text_provider",
            "attempts": 0,
            "issues": ["No connected text-review provider is available; exact metadata text is retained."],
        }

    # Keep retrying an editorial rejection. Rotate providers between attempts,
    # and only reset the pool after every configured reviewer has been tried.
    provider_pool = []
    if os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEYS"):
        provider_pool.append("gemini")
    if os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN") and os.getenv("CLOUDFLARE_WORKERS_AI_ACCOUNT_ID"):
        provider_pool.append("cloudflare_workers_ai")
    if os.getenv("OPENROUTER_API_KEY"):
        provider_pool.append("openrouter")
    if os.getenv("ZAI_API_KEY"):
        provider_pool.append("zai")
    if os.getenv("GROQ_API_KEY"):
        provider_pool.append("groq")

    current = original
    issues: list[str] = []
    providers: list[str] = []
    excluded_providers: set[str] = set()
    attempts = 0

    while True:
        attempts += 1
        provider = None
        try:
            raw, provider = _call_title_proofreader(
                _proofreader_prompt(current, context, "; ".join(issues)),
                excluded_providers=excluded_providers,
            )
            if provider and provider not in providers:
                providers.append(provider)
            result = _extract_json_object(raw)
            candidate = " ".join(str(result.get("corrected_title") or current).split())[:240]

            if not _safe_spelling_correction(current, candidate):
                issues = ["The proofreader attempted a broader rewrite instead of a spelling-only correction."]
                print(
                    f"Thumbnail title agent rejected a broad rewrite on review {attempts}; rotating to another reviewer.",
                    flush=True,
                )
                if provider:
                    excluded_providers.add(provider)
                if provider_pool and excluded_providers.issuperset(provider_pool):
                    excluded_providers.clear()
                    time.sleep(2)
                continue

            current = candidate
            response_issues = result.get("issues")
            issues = [str(item)[:180] for item in response_issues] if isinstance(response_issues, list) else []
            approved = result.get("approved") is True and not issues
            if approved:
                status = "passed" if current == original else "corrected_and_passed"
                print(
                    "Thumbnail title agent approved the corrected title after "
                    f"{attempts} review attempt(s).",
                    flush=True,
                )
                return current, {
                    "status": status,
                    "attempts": attempts,
                    "provider": provider,
                    "providers_tried": providers,
                    "issues": [],
                    "original_title_changed": current != original,
                }

            if not issues:
                issues = ["The reviewer rejected the title without identifying a specific remaining issue."]
            print(
                f"Thumbnail title agent rejected review {attempts}; "
                "keeping the safe correction and requesting another review.",
                flush=True,
            )
            if provider:
                excluded_providers.add(provider)

        except Exception as exc:
            if provider:
                excluded_providers.add(provider)
            issues = [f"Proofreader unavailable: {type(exc).__name__}"]
            print(
                f"Thumbnail title agent could not complete review {attempts}; "
                "rotating to another provider and retrying.",
                file=sys.stderr,
                flush=True,
            )
            time.sleep(min(5 + attempts, 30))

        if provider_pool and excluded_providers.issuperset(provider_pool):
            excluded_providers.clear()
            print(
                "Thumbnail title reviewers exhausted their current rotation; "
                "restarting the reviewer pool for another correction cycle.",
                flush=True,
            )
            time.sleep(2)


def save_thumbnail(image: Image.Image, path: Path = THUMBNAIL_FILE) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    fitted = ImageOps.fit(image.convert("RGB"), (SIZE, SIZE), method=Image.Resampling.LANCZOS)
    for quality in (92, 86, 80, 74, 68):
        fitted.save(path, format="JPEG", quality=quality, optimize=True, progressive=True)
        if path.stat().st_size <= MAX_BYTES:
            break
    else:
        path.unlink(missing_ok=True)
        raise RuntimeError("Thumbnail could not be compressed below the 5 MB upload limit.")
    with Image.open(path) as image_check:
        image_check.verify()
    with Image.open(path) as image_check:
        width, height = image_check.size
    if width < 400 or height < 400:
        raise RuntimeError("Thumbnail is below the 400x400 minimum size.")
    return {"file": path.name, "format": "JPEG", "width": width, "height": height, "size_bytes": path.stat().st_size}


def generate_thumbnail(
    title: str,
    category: str,
    *,
    api_token: str = "",
    account_id: str = "",
    output_path: Path = THUMBNAIL_FILE,
    title_context: str = "",
    reviewer_enabled: bool = True,
) -> dict:
    original_title = " ".join(str(title).split())[:240]
    title, title_review = proofread_title(original_title, title_context, enabled=reviewer_enabled)
    provider = "cloudflare_workers_ai"
    fallback_reason = None
    background = None
    rejected_count = 0
    background_review: dict[str, Any] = {"status": "not_checked", "attempts": 0, "rejected_words": []}

    if not is_ocr_available():
        # Without OCR the generated art cannot be checked for accidental text.
        # Use the geometric renderer, whose background contains no generated text.
        provider = "local_fallback"
        fallback_reason = "OCR reviewer unavailable; used deterministic text-free artwork."
        background = create_local_fallback_background(title)
        background_review = {
            "status": "passed_with_text_free_fallback",
            "attempts": 0,
            "rejected_words": [],
            "reason": "Generated image backgrounds were not used without an OCR reviewer.",
        }
    else:
        feedback = ""
        for attempt in range(1, MAX_BACKGROUND_REJECTIONS + 1):
            try:
                candidate = generate_cloudflare_background(
                    title, category, api_token, account_id, rejection_feedback=feedback,
                )
            except Exception as exc:
                provider = "local_fallback"
                fallback_reason = f"{type(exc).__name__}: {str(exc)[:200]}"
                print(
                    "Cloudflare thumbnail generation unavailable; using deterministic text-free artwork.",
                    file=sys.stderr, flush=True,
                )
                background = create_local_fallback_background(title)
                background_review = {
                    "status": "passed_with_text_free_fallback",
                    "attempts": attempt - 1,
                    "rejected_words": [],
                    "reason": fallback_reason,
                }
                break

            scan = inspect_background_for_text(candidate)
            if not scan.get("has_text"):
                background = candidate
                background_review = {
                    "status": "passed",
                    "attempts": attempt,
                    "rejections_repaired": rejected_count,
                    "rejected_words": [],
                    "ocr_available": scan.get("available", False),
                }
                print(
                    f"Thumbnail reviewer approved the generated background on attempt {attempt}.",
                    flush=True,
                )
                break

            rejected_count += 1
            found_words = [item["word"] for item in scan.get("words", [])]
            feedback = "visible text or pseudo-writing was detected (" + ", ".join(found_words[:8]) + ")"
            background_review = {
                "status": "rejected_then_retried",
                "attempts": attempt,
                "rejections_repaired": rejected_count,
                "rejected_words": found_words[:12],
                "reason": "The thumbnail reviewer detected visible writing in an area that must be text-free.",
            }
            print(
                f"Thumbnail reviewer rejected generated background attempt {attempt}; detected visible text. Regenerating instead of failing the episode.",
                file=sys.stderr, flush=True,
            )

        if background is None:
            # A finite provider retry budget prevents runaway image costs. The
            # reviewer rejection does not fail the job: the safe local art
            # generator removes the text source, then the same cover composer
            # adds the exact proofread title string.
            provider = "local_fallback"
            fallback_reason = "Generated background repeatedly failed the no-text review."
            background = create_local_fallback_background(title)
            background_review = {
                **background_review,
                "status": "passed_with_text_free_fallback",
                "attempts": MAX_BACKGROUND_REJECTIONS,
                "rejections_repaired": rejected_count,
                "reason": fallback_reason,
            }
            print(
                "Generated backgrounds did not pass the no-text review; switched to deterministic text-free artwork. Episode continues.",
                flush=True,
            )

    cover = compose_cover(background, title, category)
    details = save_thumbnail(cover, output_path)
    title_review_passed = title_review.get("status") in {"passed", "corrected_and_passed"}
    title_review_disabled = title_review.get("status") == "disabled"
    background_review_passed = (
        background_review.get("status") in {"passed", "passed_with_text_free_fallback"}
    )
    overall_review_status = (
        "passed" if title_review_passed and background_review_passed
        else "reviewer_disabled" if title_review_disabled
        else "needs_manual_title_review" if not title_review_passed
        else "passed_with_fallback"
    )
    info = {
        **details,
        "provider": provider,
        "model": MODEL if provider == "cloudflare_workers_ai" else None,
        "fallback_reason": fallback_reason,
        "title": title,
        "title_rendered_from_metadata_text": True,
        "review": {
            "agent": "thumbnail_reviewer",
            "status": overall_review_status,
            "title_spelling": title_review,
            "background_text": background_review,
            "rejections_triggered_repairs": True,
        },
    }
    output_path.with_name("thumbnail.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Thumbnail quality gate passed: {details['width']}x{details['height']} JPEG "
        f"({details['size_bytes'] / 1024:.0f} KB; provider: {provider}; "
        f"background review attempts: {background_review.get('attempts', 0)}).",
        flush=True,
    )
    return info


def main() -> None:
    if not METADATA_FILE.exists():
        raise FileNotFoundError("Episode metadata is required before generating the thumbnail.")
    with METADATA_FILE.open("r", encoding="utf-8") as file:
        metadata = json.load(file)
    if not isinstance(metadata, dict):
        raise ValueError("Episode metadata must be a JSON object.")
    title = str(metadata.get("title") or "Podcast episode").strip()
    category = str(os.getenv("PODCAST_CATEGORY", "General")).strip() or "General"
    if not title:
        raise ValueError("Episode title is missing for thumbnail generation.")

    context = ""
    if NARRATION_FILE.exists():
        context = NARRATION_FILE.read_text(encoding="utf-8")[:3500]
    reviewer_enabled = os.getenv("PODCASTI_THUMBNAIL_REVIEWER_ENABLED", "true").strip().casefold() in {"1", "true", "yes", "on"}
    info = generate_thumbnail(
        title,
        category,
        api_token=os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN", ""),
        account_id=os.getenv("CLOUDFLARE_WORKERS_AI_ACCOUNT_ID", ""),
        title_context=context,
        reviewer_enabled=reviewer_enabled,
    )
    corrected_title = str(info.get("title") or title).strip()
    if corrected_title and corrected_title != title:
        metadata["title"] = corrected_title
        METADATA_FILE.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Saved the proofread title back to episode metadata so the image and publishing title match.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
