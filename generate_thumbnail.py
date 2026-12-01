#!/usr/bin/env python3
"""Create episode artwork with Cloudflare FLUX and a local Pillow fallback."""
from __future__ import annotations
import base64
import hashlib
import io
import json
import os
import sys
from pathlib import Path

import requests
from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "output" / "episode"
METADATA_FILE = OUTPUT_DIR / "youtube_metadata.json"
THUMBNAIL_FILE = OUTPUT_DIR / "thumbnail.jpg"
MODEL = "@cf/black-forest-labs/flux-1-schnell"
SIZE = 1400
MAX_BYTES = 5 * 1024 * 1024
PALETTES = [
    ((10, 20, 42), (17, 82, 104), (255, 185, 90)),
    ((22, 17, 47), (77, 48, 112), (255, 177, 104)),
    ((8, 35, 40), (18, 106, 100), (255, 203, 104)),
    ((35, 20, 28), (120, 48, 58), (255, 190, 113)),
    ((18, 26, 51), (55, 75, 133), (123, 207, 211)),
]


def build_image_prompt(title: str, category: str) -> str:
    title = " ".join(str(title).split())[:240]
    category = " ".join(str(category).split())[:80] or "General"
    return (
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
        "STRICT VISUAL EXCLUSIONS: no text of any kind; no letters, numbers, words, glyphs, pseudo-writing, "
        "captions, headlines, typography, lettering, signs, labels, screens, jerseys, banners, posters, "
        "book covers, album covers, packaging, logos, emblems, team marks, trademarks, watermarks, "
        "signatures, UI, borders, collages or embedded graphic layouts. "
        "COPYRIGHT-SAFE ART DIRECTION: create an independent concept, not a recreation or close variation "
        "of any existing image, photograph, illustration, poster, advertisement, film frame, game art, "
        "comic, character, mascot, product design or distinctive composition. Do not imitate or reference "
        "the style of any named or living artist, photographer, studio, creator or brand. Do not depict "
        "recognizable celebrities, public figures, fictional characters or identifiable private people. "
        "Use non-identifiable silhouettes only when a human figure is essential. Avoid recognizable "
        "trademarks, uniforms, signature costumes and branded objects. No source image is supplied or "
        "authorized. The result must be a fresh, standalone visual interpretation of the topic."
    )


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


def generate_cloudflare_background(title: str, category: str, token: str, account_id: str) -> Image.Image:
    if not token.strip() or not account_id.strip():
        raise ValueError("Cloudflare Workers AI image credentials are not configured.")
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id.strip()}/ai/run/{MODEL}"
    response = requests.post(
        url,
        headers={"Authorization": f"Bearer {token.strip()}", "Content-Type": "application/json"},
        json={"prompt": build_image_prompt(title, category), "steps": 4},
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
    lines, current = [], ""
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
    if len(lines) > 4:
        lines = lines[:3] + [" ".join(lines[3:])]
        while len(lines[3]) > 4 and draw.textbbox((0, 0), lines[3], font=font)[2] > width:
            lines[3] = lines[3].rsplit(" ", 1)[0]
        lines[3] = lines[3].rstrip(" ,;:-") + "…"
    return lines


def compose_cover(background: Image.Image, title: str, category: str) -> Image.Image:
    image = ImageOps.fit(background.convert("RGB"), (SIZE, SIZE), method=Image.Resampling.LANCZOS).convert("RGBA")

    # Mask the full title-safe area with an opaque panel. This deliberately
    # hides any accidental pseudo-lettering FLUX may create behind the title.
    shade = Image.new("RGBA", image.size, (0, 0, 0, 0))
    shade_draw = ImageDraw.Draw(shade)
    for y in range(720, 880):
        progress = (y - 720) / 160
        alpha = int(255 * progress)
        shade_draw.line((0, y, SIZE, y), fill=(4, 9, 19, alpha))
    shade_draw.rectangle((0, 880, SIZE, SIZE), fill=(4, 9, 19, 255))
    image = Image.alpha_composite(image, shade)

    draw = ImageDraw.Draw(image)
    title_font = _load_font(76, True)
    # The title is the only text placed over the generated artwork. Category
    # is used to guide the visual prompt, not rendered as a second label.
    lines = _wrap_title(draw, title, title_font, 1200)
    y = 925 if len(lines) > 3 else 965
    for line in lines:
        draw.text((96, y), line, font=title_font, fill="white", stroke_width=2, stroke_fill=(0, 0, 0, 150))
        box = draw.textbbox((96, y), line, font=title_font, stroke_width=2)
        y += max(86, box[3] - box[1] + 12)
    draw.rounded_rectangle((96, 870, 330, 880), radius=5, fill=(255, 193, 111, 255))
    return image.convert("RGB")


def save_thumbnail(image: Image.Image, path: Path = THUMBNAIL_FILE) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    fitted = ImageOps.fit(image.convert("RGB"), (SIZE, SIZE), method=Image.Resampling.LANCZOS)
    for quality in (92, 86, 80, 74, 68):
        fitted.save(path, format="JPEG", quality=quality, optimize=True, progressive=True)
        if path.stat().st_size <= MAX_BYTES:
            break
    else:
        path.unlink(missing_ok=True)
        raise RuntimeError("Thumbnail could not be compressed below Spreaker's 5 MB limit.")
    with Image.open(path) as image_check:
        image_check.verify()
    with Image.open(path) as image_check:
        width, height = image_check.size
    if width < 400 or height < 400:
        raise RuntimeError("Thumbnail is below Spreaker's 400x400 minimum size.")
    return {"file": path.name, "format": "JPEG", "width": width, "height": height, "size_bytes": path.stat().st_size}


def generate_thumbnail(title: str, category: str, *, api_token: str = "", account_id: str = "", output_path: Path = THUMBNAIL_FILE) -> dict:
    provider, fallback_reason = "cloudflare_workers_ai", None
    try:
        background = generate_cloudflare_background(title, category, api_token, account_id)
        print(f"Thumbnail background generated with {MODEL}.", flush=True)
    except Exception as exc:
        provider = "local_fallback"
        fallback_reason = f"{type(exc).__name__}: {str(exc)[:240]}"
        print(f"Cloudflare thumbnail generation unavailable; creating local fallback cover ({type(exc).__name__}).", file=sys.stderr, flush=True)
        background = create_local_fallback_background(title)
    details = save_thumbnail(compose_cover(background, title, category), output_path)
    info = {**details, "provider": provider, "model": MODEL if provider == "cloudflare_workers_ai" else None, "fallback_reason": fallback_reason}
    output_path.with_name("thumbnail.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Thumbnail ready: {details['width']}x{details['height']} JPEG ({details['size_bytes'] / 1024:.0f} KB; provider: {provider}).", flush=True)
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
    # Use only validated metadata, never source URLs, feed labels, or outlet names.
    generate_thumbnail(title, category, api_token=os.getenv("CLOUDFLARE_WORKERS_AI_API_TOKEN", ""), account_id=os.getenv("CLOUDFLARE_WORKERS_AI_ACCOUNT_ID", ""))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
