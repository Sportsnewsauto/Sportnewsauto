import json
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import requests

from ai_provider_fallback import (
    CLOUDFLARE_WORKERS_AI_MODEL,
    OPENROUTER_FREE_ROUTER_MODEL,
    NVIDIA_NIM_MODEL,
    OPENROUTER_MAX_ATTEMPTS,
    ZAI_MODEL,
    FreeProviderError,
    OpenRouterError,
    generate_cloudflare_workers_ai_content,
    generate_openrouter_content,
    generate_zai_content,
    generate_nvidia_nim_content,
    is_provider_quota_error,
    RUN_DISABLED_PROVIDERS,
    disable_provider_for_run,
    provider_enabled_for_run,
    parse_gemini_api_keys,
    generate_gemini_content,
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
    def test_routes_only_through_openrouter_free_model_pool(self, post, sleep):
        post.return_value = fake_response({
            "choices": [{"message": {"content": "An original test script."}}],
        })

        result = generate_openrouter_content("Write a test.", "test-openrouter-key")

        self.assertIsInstance(result, SimpleNamespace)
        self.assertEqual(result.text, "An original test script.")
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["model"], OPENROUTER_FREE_ROUTER_MODEL)
        self.assertEqual(OPENROUTER_FREE_ROUTER_MODEL, "openrouter/free")
        self.assertNotIn("models", payload)
        self.assertEqual(
            post.call_args.kwargs["headers"]["Authorization"],
            "Bearer test-openrouter-key",
        )
        self.assertEqual(post.call_args.kwargs["timeout"], (15, 120))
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


class AdditionalProviderFallbackTests(unittest.TestCase):
    ACCOUNT_ID = "a" * 32

    @patch("ai_provider_fallback.requests.post")
    def test_nvidia_nim_uses_fixed_free_prototype_model(self, post):
        post.return_value = fake_response({
            "choices": [{"message": {"content": "NVIDIA test draft."}}],
        })

        result = generate_nvidia_nim_content("Write a test.", "test-nvidia-key")

        self.assertEqual(result.text, "NVIDIA test draft.")
        self.assertEqual(post.call_args.args[0], "https://integrate.api.nvidia.com/v1/chat/completions")
        self.assertEqual(post.call_args.kwargs["json"]["model"], NVIDIA_NIM_MODEL)
        self.assertFalse(post.call_args.kwargs["json"]["stream"])
        self.assertEqual(post.call_args.kwargs["json"]["reasoning_effort"], "low")
        self.assertEqual(NVIDIA_NIM_MODEL, "nvidia/nemotron-3.5-super-vl-120b-a12b")

    @patch("ai_provider_fallback.requests.post")
    def test_cloudflare_uses_gemma_4_model_and_account_scoped_endpoint(self, post):
        post.return_value = fake_response({
            "choices": [{"message": {"content": "Cloudflare test script."}}],
        })

        result = generate_cloudflare_workers_ai_content(
            "Write a test.",
            "test-cloudflare-token",
            self.ACCOUNT_ID,
        )

        self.assertEqual(result.text, "Cloudflare test script.")
        args = post.call_args
        self.assertEqual(
            args.args[0],
            f"https://api.cloudflare.com/client/v4/accounts/{self.ACCOUNT_ID}/ai/v1/chat/completions",
        )
        self.assertEqual(args.kwargs["headers"]["Authorization"], "Bearer test-cloudflare-token")
        self.assertEqual(args.kwargs["json"]["model"], CLOUDFLARE_WORKERS_AI_MODEL)
        self.assertEqual(args.kwargs["timeout"], (15, 120))
        self.assertEqual(CLOUDFLARE_WORKERS_AI_MODEL, "@cf/google/gemma-4-26b-a4b-it")

    @patch("ai_provider_fallback.requests.post")
    def test_cloudflare_rejects_invalid_account_id_before_request(self, post):
        with self.assertRaisesRegex(FreeProviderError, "Account ID is invalid"):
            generate_cloudflare_workers_ai_content(
                "Write a test.",
                "test-cloudflare-token",
                "not-an-account-id",
            )
        post.assert_not_called()

    @patch("ai_provider_fallback.requests.post")
    def test_zai_uses_fixed_free_glm_model_and_official_api_endpoint(self, post):
        post.return_value = fake_response({
            "choices": [{"message": {"content": "Z.AI test script."}}],
        })

        result = generate_zai_content("Write a test.", "test-zai-key")

        self.assertEqual(result.text, "Z.AI test script.")
        args = post.call_args
        self.assertEqual(args.args[0], "https://api.z.ai/api/paas/v4/chat/completions")
        self.assertEqual(args.kwargs["headers"]["Authorization"], "Bearer test-zai-key")
        self.assertEqual(args.kwargs["json"]["model"], ZAI_MODEL)
        self.assertEqual(args.kwargs["timeout"], (15, 120))
        self.assertEqual(ZAI_MODEL, "glm-4.7-flash")

    @patch("ai_provider_fallback.time.sleep")
    @patch("ai_provider_fallback.requests.post")
    def test_additional_providers_do_not_retry_429(self, post, sleep):
        post.return_value = fake_response(
            {"error": {"message": "rate limit"}},
            status=429,
            text="daily limit",
        )

        with self.assertRaisesRegex(FreeProviderError, "rate limit"):
            generate_cloudflare_workers_ai_content("Write.", "token", self.ACCOUNT_ID)
        self.assertEqual(post.call_count, 1)

        post.reset_mock()
        with self.assertRaisesRegex(FreeProviderError, "rate limit"):
            generate_zai_content("Write.", "token")
        self.assertEqual(post.call_count, 1)
        sleep.assert_not_called()

    @patch("ai_provider_fallback.requests.post")
    def test_additional_providers_validate_required_metadata_json(self, post):
        post.return_value = fake_response({
            "choices": [{
                "message": {
                    "content": '{"title":"Episode","description":"Summary","tags":["news"]}',
                },
            }],
        })

        result = generate_zai_content(
            "Return metadata.",
            "test-zai-key",
            required_json_fields=("title", "description", "tags"),
        )

        self.assertEqual(result["title"], "Episode")
        self.assertEqual(result["tags"], ["news"])





class ProviderQuotaDetectionTests(unittest.TestCase):
    def test_http_429_is_detected_without_retrying_same_provider(self):
        error = requests.HTTPError("HTTP 429 Too Many Requests")
        error.response = SimpleNamespace(status_code=429)
        self.assertTrue(is_provider_quota_error(error))

    def test_google_api_code_429_is_detected(self):
        error = RuntimeError("quota exceeded")
        error.code = 429
        self.assertTrue(is_provider_quota_error(error))

    def test_resource_exhausted_marker_is_detected(self):
        self.assertTrue(is_provider_quota_error(RuntimeError("RESOURCE_EXHAUSTED")))

    def test_server_error_is_not_misclassified_as_quota_exhaustion(self):
        error = requests.HTTPError("HTTP 503 Service Unavailable")
        error.response = SimpleNamespace(status_code=503)
        self.assertFalse(is_provider_quota_error(error))




class ProviderCircuitBreakerTests(unittest.TestCase):
    def tearDown(self):
        RUN_DISABLED_PROVIDERS.clear()

    def test_provider_is_skipped_for_remaining_generation_process(self):
        self.assertTrue(provider_enabled_for_run("groq"))
        disable_provider_for_run("groq")
        self.assertFalse(provider_enabled_for_run("groq"))
        self.assertTrue(provider_enabled_for_run("gemini"))

    def test_provider_names_are_normalized_and_unknown_names_ignored(self):
        disable_provider_for_run(" OpenRouter ")
        disable_provider_for_run("unknown")
        self.assertFalse(provider_enabled_for_run("openrouter"))
        self.assertFalse(provider_enabled_for_run("unknown"))



class GeminiKeyParsingTests(unittest.TestCase):
    @patch("ai_provider_fallback.time.sleep")
    def test_rotates_to_backup_key_when_primary_hits_quota(self, sleep):
        requested_keys = []

        client_http_options = []

        class FakeClient:
            def __init__(self, api_key, http_options=None):
                requested_keys.append(api_key)
                client_http_options.append(http_options)
                if api_key == "primary-key":
                    def fail_with_quota(**kwargs):
                        error = RuntimeError("RESOURCE_EXHAUSTED")
                        error.code = 429
                        raise error
                    self.models = SimpleNamespace(generate_content=fail_with_quota)
                else:
                    self.models = SimpleNamespace(
                        generate_content=lambda **kwargs: SimpleNamespace(text="Backup response")
                    )

        fake_google = ModuleType("google")
        fake_genai = ModuleType("google.genai")
        fake_types = ModuleType("google.genai.types")
        fake_types.GenerateContentConfig = lambda **kwargs: kwargs
        fake_types.HttpOptions = lambda **kwargs: SimpleNamespace(**kwargs)
        fake_types.HttpRetryOptions = lambda **kwargs: SimpleNamespace(**kwargs)
        fake_genai.Client = FakeClient
        fake_genai.types = fake_types
        fake_google.genai = fake_genai

        with patch.dict("sys.modules", {
            "google": fake_google,
            "google.genai": fake_genai,
            "google.genai.types": fake_types,
        }):
            result = generate_gemini_content(
                "Write a test.",
                ["primary-key", "backup-key"],
                model="gemini-test-model",
                max_attempts_per_key=2,
            )

        self.assertEqual(requested_keys, ["primary-key", "backup-key"])
        self.assertEqual(result.text, "Backup response")
        self.assertEqual(result.key_number, 2)
        self.assertEqual(len(client_http_options), 2)
        for options in client_http_options:
            self.assertEqual(options.timeout, 120_000)
            self.assertEqual(options.retry_options.attempts, 1)
        sleep.assert_not_called()

    def test_reads_legacy_single_key(self):
        self.assertEqual(parse_gemini_api_keys("primary-key-123"), ["primary-key-123"])

    def test_reads_primary_and_backup_key_bundle(self):
        self.assertEqual(
            parse_gemini_api_keys(serialized_keys='{"api_keys":["primary-key-123","backup-key-456"]}'),
            ["primary-key-123", "backup-key-456"],
        )

    def test_reads_json_list_and_deduplicates_keys(self):
        self.assertEqual(
            parse_gemini_api_keys(
                serialized_keys='["backup-key-456","primary-key-123","backup-key-456"]'
            ),
            ["backup-key-456", "primary-key-123"],
        )

    def test_ignores_blank_and_non_string_key_values(self):
        self.assertEqual(
            parse_gemini_api_keys(serialized_keys='{"api_keys":["","primary-key-123",7,null]}'),
            ["primary-key-123"],
        )


if __name__ == "__main__":
    unittest.main()
