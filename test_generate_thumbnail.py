import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import generate_thumbnail as thumbnails


def encoded_png() -> str:
    image = Image.new("RGB", (600, 600), (35, 90, 130))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def clean_scan(_image=None):
    return {"available": True, "has_text": False, "words": []}


def rejected_scan():
    return {"available": True, "has_text": True, "words": [{"word": "WELC0ME", "confidence": 91.0}]}


class GenerateThumbnailTests(unittest.TestCase):
    @patch("generate_thumbnail.proofread_title", side_effect=lambda title, context, enabled=True: (title, {"status": "passed"}))
    def test_generates_square_cover_with_local_fallback_when_cloudflare_is_not_configured(self, proofread):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "thumbnail.jpg"
            result = thumbnails.generate_thumbnail(
                "A story about ocean science", "Science", output_path=output
            )
            self.assertEqual(result["provider"], "local_fallback")
            self.assertTrue(output.exists())
            self.assertLessEqual(output.stat().st_size, thumbnails.MAX_BYTES)
            with Image.open(output) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertEqual(image.size, (1400, 1400))
            info = json.loads(output.with_name("thumbnail.json").read_text(encoding="utf-8"))
            self.assertEqual(info["provider"], "local_fallback")
            self.assertIsNotNone(info["fallback_reason"])
            self.assertTrue(info["title_rendered_from_metadata_text"])

    @patch("generate_thumbnail.is_ocr_available", return_value=True)
    @patch("generate_thumbnail.inspect_background_for_text", side_effect=clean_scan)
    @patch("generate_thumbnail.proofread_title", side_effect=lambda title, context, enabled=True: (title, {"status": "passed"}))
    @patch("generate_thumbnail.requests.post")
    def test_uses_cloudflare_flux_only_after_background_passes_no_text_review(
        self, post, proofread, scan, ocr_available
    ):
        post.return_value = Mock(ok=True, json=lambda: {"result": {"image": encoded_png()}})
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "thumbnail.jpg"
            result = thumbnails.generate_thumbnail(
                "A story about ocean science", "Science",
                api_token="test-token", account_id="test-account", output_path=output,
            )
            self.assertEqual(result["provider"], "cloudflare_workers_ai")
            self.assertEqual(result["model"], "@cf/black-forest-labs/flux-1-schnell")
            self.assertEqual(post.call_count, 1)
            args, kwargs = post.call_args
            self.assertIn("/accounts/test-account/ai/run/@cf/black-forest-labs/flux-1-schnell", args[0])
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-token")
            self.assertEqual(kwargs["json"]["steps"], 4)
            self.assertIn("A story about ocean science", kwargs["json"]["prompt"])
            self.assertIn("no text", kwargs["json"]["prompt"].lower())
            self.assertIn("lower 40 percent", kwargs["json"]["prompt"])
            self.assertIn("do not imitate", kwargs["json"]["prompt"].lower())
            self.assertIn("no source image is supplied", kwargs["json"]["prompt"].lower())
            self.assertEqual(kwargs["timeout"], (20, 180))
            self.assertEqual(result["review"]["status"], "passed")
            self.assertEqual(result["review"]["background_text"]["status"], "passed")
            with Image.open(output) as image:
                self.assertEqual(image.size, (1400, 1400))

    @patch("generate_thumbnail.requests.post", side_effect=OSError("provider unavailable"))
    @patch("generate_thumbnail.is_ocr_available", return_value=True)
    @patch("generate_thumbnail.proofread_title", side_effect=lambda title, context, enabled=True: (title, {"status": "passed"}))
    def test_provider_failure_does_not_block_safe_local_thumbnail(self, proofread, ocr_available, post):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "thumbnail.jpg"
            result = thumbnails.generate_thumbnail(
                "A story about climate policy", "News",
                api_token="test-token", account_id="test-account", output_path=output,
            )
            self.assertEqual(result["provider"], "local_fallback")
            self.assertTrue(output.exists())
            post.assert_called_once()
            self.assertEqual(result["review"]["status"], "passed")

    @patch("generate_thumbnail.is_ocr_available", return_value=True)
    @patch("generate_thumbnail.proofread_title", side_effect=lambda title, context, enabled=True: (title, {"status": "passed"}))
    @patch("generate_thumbnail.generate_cloudflare_background")
    @patch("generate_thumbnail.inspect_background_for_text", side_effect=[rejected_scan(), rejected_scan(), rejected_scan()])
    def test_rejected_background_is_retried_then_replaced_with_text_free_art(
        self, scan, generate_background, proofread, ocr_available
    ):
        generate_background.return_value = Image.new("RGB", (600, 600), (40, 70, 100))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "thumbnail.jpg"
            result = thumbnails.generate_thumbnail(
                "A story about climate policy", "News",
                api_token="test-token", account_id="test-account", output_path=output,
            )
            self.assertEqual(generate_background.call_count, 3)
            self.assertEqual(result["provider"], "local_fallback")
            self.assertIn("repeatedly failed", result["fallback_reason"])
            self.assertEqual(result["review"]["status"], "passed")
            self.assertEqual(result["review"]["background_text"]["status"], "passed_with_text_free_fallback")
            self.assertEqual(result["review"]["background_text"]["rejections_repaired"], 3)
            self.assertTrue(output.exists())

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-proofreader-key"}, clear=False)
    @patch("generate_thumbnail._call_title_proofreader", side_effect=[
        (json.dumps({"approved": False, "corrected_title": "The Climate Crisis", "issues": ["Corrected a typo."]}), "gemini"),
        (json.dumps({"approved": True, "corrected_title": "The Climate Crisis", "issues": []}), "gemini"),
    ])
    def test_title_proofreader_repairs_spelling_then_rechecks_until_approved(self, proofreader):
        title, review = thumbnails.proofread_title(
            "The Climte Crisis", "The episode discusses climate risks and policy."
        )
        self.assertEqual(title, "The Climate Crisis")
        self.assertEqual(review["status"], "corrected_and_passed")
        self.assertEqual(review["attempts"], 2)
        self.assertEqual(proofreader.call_count, 2)

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-proofreader-key"}, clear=False)
    @patch("generate_thumbnail.time.sleep")
    @patch("generate_thumbnail._call_title_proofreader", side_effect=[
        (json.dumps({"approved": True, "corrected_title": "The Entirely Different Story", "issues": []}), "gemini"),
        (json.dumps({"approved": True, "corrected_title": "The Climate Crisis", "issues": []}), "gemini"),
    ])
    def test_broad_rewrite_rejection_rotates_and_retries_until_title_is_approved(self, proofreader, sleep):
        title, review = thumbnails.proofread_title("The Climate Crisis", "Climate context.")
        self.assertEqual(title, "The Climate Crisis")
        self.assertEqual(review["status"], "passed")
        self.assertEqual(review["attempts"], 2)
        self.assertEqual(proofreader.call_count, 2)

    def test_prompt_uses_original_artwork_and_accepts_targeted_rejection_feedback(self):
        prompt = thumbnails.build_image_prompt(
            "An episode title", "General", "the previous image included fake lettering"
        )
        self.assertIn("An episode title", prompt)
        self.assertIn("General", prompt)
        self.assertIn("no text", prompt.lower())
        self.assertIn("lower 40 percent", prompt.lower())
        self.assertIn("do not imitate", prompt.lower())
        self.assertIn("no source image is supplied", prompt.lower())
        self.assertIn("fake lettering", prompt.lower())
        self.assertNotIn("publisher.example", prompt.lower())

    def test_title_wrapping_never_discards_words_or_adds_ellipsis(self):
        image = Image.new("RGB", (1400, 1400))
        draw = ImageDraw.Draw(image)
        title = " ".join(["Accurate"] * 18 + ["Climate", "Research", "Explained"])
        lines = thumbnails._wrap_title(draw, title, thumbnails._load_font(40, True), 500)
        self.assertEqual(" ".join(lines).split(), title.split())
        self.assertFalse(any(line.endswith("…") for line in lines))

    @patch("generate_thumbnail.is_ocr_available", return_value=True)
    @patch("generate_thumbnail.pytesseract.image_to_data", return_value={
        "text": ["", "WELC0ME", "NOW"], "conf": ["-1", "92", "87"]
    })
    def test_background_ocr_flags_recognizable_embedded_text(self, image_to_data, ocr_available):
        result = thumbnails.inspect_background_for_text(Image.new("RGB", (1400, 1400), "white"))
        self.assertTrue(result["has_text"])
        self.assertEqual([item["word"] for item in result["words"]], ["WELC0ME", "NOW"])


if __name__ == "__main__":
    unittest.main()
