import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import upload_spreaker as uploader


class UploadSpreakerThumbnailTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.thumbnail = Path(self.temp.name) / "thumbnail.jpg"
        Image.new("RGB", (1400, 1400), (25, 70, 110)).save(self.thumbnail, format="JPEG")
        self.info = Path(self.temp.name) / "thumbnail.json"
        self.info.write_text('{"provider":"local_fallback"}', encoding="utf-8")
        self.original_thumbnail = uploader.THUMBNAIL_FILE
        self.original_info = uploader.THUMBNAIL_INFO_FILE
        uploader.THUMBNAIL_FILE = self.thumbnail
        uploader.THUMBNAIL_INFO_FILE = self.info
        self.addCleanup(setattr, uploader, "THUMBNAIL_FILE", self.original_thumbnail)
        self.addCleanup(setattr, uploader, "THUMBNAIL_INFO_FILE", self.original_info)

    @patch("upload_spreaker.requests.post")
    def test_uploads_valid_image_as_spreaker_image_file(self, post):
        def response_for_request(*args, **kwargs):
            self.assertIn("/v2/episodes/12345", args[0])
            self.assertEqual(kwargs["files"]["image_file"][0], "thumbnail.jpg")
            self.assertEqual(kwargs["files"]["image_file"][2], "image/jpeg")
            self.assertGreater(len(kwargs["files"]["image_file"][1].read()), 0)
            return Mock(ok=True, json=lambda: {"response": {"episode": {"episode_id": 12345}}})
        post.side_effect = response_for_request

        result = uploader.upload_episode_thumbnail("12345", {"Authorization": "Bearer test"})
        self.assertTrue(result["success"])
        self.assertEqual(result["width"], 1400)
        self.assertEqual(result["height"], 1400)
        self.assertEqual(result["generation"]["provider"], "local_fallback")
        post.assert_called_once()

    @patch("upload_spreaker.requests.post")
    def test_spreaker_image_error_is_reported_without_raising(self, post):
        post.return_value = Mock(ok=False, status_code=422, text="invalid image")
        result = uploader.upload_episode_thumbnail("12345", {})
        self.assertFalse(result["success"])
        self.assertEqual(result["http_status"], 422)

    @patch("upload_spreaker.requests.post")
    def test_missing_thumbnail_is_non_fatal_and_does_not_call_spreaker(self, post):
        uploader.THUMBNAIL_FILE = Path(self.temp.name) / "missing.jpg"
        result = uploader.upload_episode_thumbnail("12345", {})
        self.assertFalse(result["success"])
        post.assert_not_called()

    @patch("upload_spreaker.requests.post")
    def test_rejects_images_below_spreaker_minimum_size(self, post):
        Image.new("RGB", (300, 300), (25, 70, 110)).save(self.thumbnail, format="JPEG")
        result = uploader.upload_episode_thumbnail("12345", {})
        self.assertFalse(result["success"])
        self.assertIn("400x400", result["error"])
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
