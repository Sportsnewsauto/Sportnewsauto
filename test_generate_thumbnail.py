import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import generate_thumbnail as thumbnails


def encoded_png() -> str:
    image = Image.new("RGB", (600, 600), (35, 90, 130))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


class GenerateThumbnailTests(unittest.TestCase):
    def test_generates_square_cover_with_local_fallback_when_cloudflare_is_not_configured(self):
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

    @patch("generate_thumbnail.requests.post")
    def test_uses_cloudflare_flux_when_credentials_are_available(self, post):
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
            self.assertIn("no text of any kind", kwargs["json"]["prompt"].lower())
            self.assertIn("lower 40 percent", kwargs["json"]["prompt"])
            self.assertIn("do not imitate", kwargs["json"]["prompt"].lower())
            self.assertIn("no source image is supplied", kwargs["json"]["prompt"].lower())
            self.assertEqual(kwargs["timeout"], (20, 180))
            with Image.open(output) as image:
                self.assertEqual(image.size, (1400, 1400))

    @patch("generate_thumbnail.requests.post", side_effect=OSError("provider unavailable"))
    def test_provider_failure_does_not_block_local_thumbnail(self, post):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "thumbnail.jpg"
            result = thumbnails.generate_thumbnail(
                "A story about climate policy", "News",
                api_token="test-token", account_id="test-account", output_path=output,
            )
            self.assertEqual(result["provider"], "local_fallback")
            self.assertTrue(output.exists())
            post.assert_called_once()

    def test_prompt_uses_title_and_category_with_original_artwork_and_text_safe_area(self):
        prompt = thumbnails.build_image_prompt("An episode title", "General")
        self.assertIn("An episode title", prompt)
        self.assertIn("General", prompt)
        self.assertIn("no text of any kind", prompt.lower())
        self.assertIn("lower 40 percent", prompt.lower())
        self.assertIn("do not imitate", prompt.lower())
        self.assertIn("no source image is supplied", prompt.lower())
        self.assertNotIn("publisher.example", prompt.lower())

    def test_composed_cover_masks_generated_background_under_single_title_overlay(self):
        background = Image.new("RGB", (600, 600), (210, 30, 30))
        cover = thumbnails.compose_cover(background, "Single clean title", "General")
        self.assertEqual(cover.size, (1400, 1400))
        self.assertEqual(cover.getpixel((1390, 1390)), (4, 9, 19))
        self.assertNotEqual(cover.getpixel((1390, 700)), (4, 9, 19))


if __name__ == "__main__":
    unittest.main()
