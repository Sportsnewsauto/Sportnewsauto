import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests

from ai_provider_fallback import (
    OPENROUTER_FREE_MODELS,
    OPENROUTER_MAX_ATTEMPTS,
    OpenRouterError,
    generate_openrouter_content,
)


def fake_response(payload, status=200, text=None):
    response = Mock()
    response.status_code = status
    response.text = text or json.dumps(payload)
    response.json.return_value = payload

    def raise_for_status():
        if status >= 400:
            error = requests.HTTPError(f"HTTP {status}")
            error.response = response
            raise error

    response.raise_for_status.side_effect = raise_for_status
    return response


class OpenRouterFallbackTests(unittest.TestCase):
    @patch("ai_provider_fallback.time.sleep")
    @patch("ai_provider_fallback.requests.post")
    def test_uses_only_the_two_free_open_weight_models(self, post, sleep):
        post.return_value = fake_response({
            "choices": [{"message": {"content": "An original test script."}}],
        })

        result = generate_openrouter_content("Write a test.", "test-openrouter-key")

        self.assertIsInstance(result, SimpleNamespace)
        self.assertEqual(result.text, "An original test script.")
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["models"], list(OPENROUTER_FREE_MODELS))
        self.assertTrue(all(model.endswith(":free") for model in payload["models"]))
        self.assertEqual(
            post.call_args.kwargs["headers"]["Authorization"],
            "Bearer test-openrouter-key",
        )
        sleep.assert_not_called()

    @patch("ai_provider_fallback.requests.post")
    def test_returns_validated_json_metadata_without_json_mode(self, post):
        post.return_value = fake_response({
            "choices": [{"message": {"content": 'Here is the JSON: {"title":"Episode","description":"Summary","tags":["one"]}'}}],
        })

        result = generate_openrouter_content(
            "Return metadata.",
            "test-key",
            required_json_fields=("title", "description", "tags"),
        )

        self.assertEqual(result["title"], "Episode")
        payload = post.call_args.kwargs["json"]
        self.assertNotIn("response_format", payload)

    @patch("ai_provider_fallback.time.sleep")
    @patch("ai_provider_fallback.requests.post")
    def test_does_not_retry_free_tier_429(self, post, sleep):
        post.return_value = fake_response({"error": {"message": "rate limit"}}, status=429, text="daily request limit")
        with self.assertRaisesRegex(OpenRouterError, "rate limit"):
            generate_openrouter_content("Write.", "test-key")
        post.assert_called_once()
        sleep.assert_not_called()

    @patch("ai_provider_fallback.time.sleep")
    @patch("ai_provider_fallback.requests.post")
    def test_permanent_auth_error_is_not_retried(self, post, sleep):
        post.return_value = fake_response({"error": {"message": "invalid key"}}, status=401)
        with self.assertRaisesRegex(OpenRouterError, "rejected"):
            generate_openrouter_content("Write.", "bad-key")
        post.assert_called_once()
        sleep.assert_not_called()

    @patch("ai_provider_fallback.time.sleep")
    @patch("ai_provider_fallback.requests.post")
    def test_retries_one_temporary_server_failure(self, post, sleep):
        post.side_effect = [
            fake_response({"error": {"message": "unavailable"}}, status=503),
            fake_response({"choices": [{"message": {"content": "Recovered response."}}]}),
        ]

        result = generate_openrouter_content("Write.", "test-key")

        self.assertEqual(result.text, "Recovered response.")
        self.assertEqual(post.call_count, OPENROUTER_MAX_ATTEMPTS)
        sleep.assert_called_once_with(2)

    @patch("ai_provider_fallback.time.sleep")
    @patch("ai_provider_fallback.requests.post")
    def test_retries_invalid_json_once_then_accepts_valid_object(self, post, sleep):
        post.side_effect = [
            fake_response({"choices": [{"message": {"content": "not json"}}]}),
            fake_response({"choices": [{"message": {"content": '{"title":"T","description":"D","tags":["x"]}'}}]}),
        ]

        result = generate_openrouter_content(
            "Return JSON.",
            "test-key",
            required_json_fields=("title", "description", "tags"),
        )

        self.assertEqual(result["title"], "T")
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
