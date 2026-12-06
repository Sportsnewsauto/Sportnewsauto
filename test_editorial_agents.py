import json
import os
import re
import sys
import unittest
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

# The lightweight worker CI environment exercises provider selection without
# installing the Google client SDK.
_fake_google = ModuleType("google")
_fake_genai = ModuleType("google.genai")
_fake_types = ModuleType("google.genai.types")
_fake_google.genai = _fake_genai
_fake_genai.types = _fake_types
with patch.dict(sys.modules, {
    "google": _fake_google,
    "google.genai": _fake_genai,
    "google.genai.types": _fake_types,
}):
    import editorial_agents


class EditorialAgentRuntimeTests(unittest.TestCase):
    def test_per_episode_setting_runs_on_scheduled_job(self):
        settings = {
            "topic_researcher": {"enabled": True, "run_frequency": "per_episode"}
        }
        with patch.dict(os.environ, {
            "PODCASTI_EDITORIAL_AGENT_SETTINGS_JSON": json.dumps(settings),
            "PODCASTI_JOB_SOURCE": "workspace_schedule",
        }, clear=False):
            self.assertTrue(editorial_agents._agent_enabled("topic_researcher"))

    def test_manual_only_setting_does_not_run_on_scheduled_job(self):
        settings = {
            "script_editor": {"enabled": True, "run_frequency": "manual"}
        }
        with patch.dict(os.environ, {
            "PODCASTI_EDITORIAL_AGENT_SETTINGS_JSON": json.dumps(settings),
            "PODCASTI_JOB_SOURCE": "workspace_schedule",
        }, clear=False):
            self.assertFalse(editorial_agents._agent_enabled("script_editor"))

    def test_manual_only_setting_runs_on_manual_job(self):
        settings = {
            "script_editor": {"enabled": True, "run_frequency": "manual"}
        }
        with patch.dict(os.environ, {
            "PODCASTI_EDITORIAL_AGENT_SETTINGS_JSON": json.dumps(settings),
            "PODCASTI_JOB_SOURCE": "manual",
        }, clear=False):
            self.assertTrue(editorial_agents._agent_enabled("script_editor"))

    def test_local_models_allow_topic_research_without_hosted_api_keys(self):
        with patch.dict(os.environ, {
            "GEMINI_API_KEY": "",
            "GEMINI_API_KEYS": "",
            "CLOUDFLARE_WORKERS_AI_API_TOKEN": "",
            "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "",
            "NVIDIA_NIM_API_KEY": "",
            "OPENROUTER_API_KEY": "",
            "ZAI_API_KEY": "",
            "PODCASTI_LOCAL_AI_ENABLED": "true",
        }, clear=False), patch.object(
            editorial_agents, "local_model_runtime_enabled", return_value=True
        ), patch.object(
            editorial_agents, "local_model_providers", return_value=["local_qwen3_4b"]
        ):
            self.assertTrue(editorial_agents._review_provider_is_available())

    def test_reviewer_falls_back_to_gemini_when_alternate_cloudflare_fails(self):
        with patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-gemini-key",
            "CLOUDFLARE_WORKERS_AI_API_TOKEN": "test-cloudflare-token",
            "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "a" * 32,
        }, clear=False), patch.object(
            editorial_agents,
            "provider_enabled_for_run",
            return_value=True,
        ), patch.object(
            editorial_agents,
            "generate_content_with_retry",
            side_effect=[
                RuntimeError("Cloudflare unavailable"),
                SimpleNamespace(text='{"decision":"revision_required"}'),
            ],
        ) as reviewer:
            result = editorial_agents._call_reviewer("repair prompt", 2)

        self.assertEqual(result, '{"decision":"revision_required"}')
        self.assertEqual(reviewer.call_args_list[0].kwargs["excluded_providers"], {"gemini"})
        self.assertEqual(reviewer.call_args_list[1].kwargs["excluded_providers"], set())
        self.assertEqual(reviewer.call_args_list[0].kwargs["provider_role"], "repair")

    def test_metadata_editor_persists_candidate_before_later_review_failure(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            story_path = root / "selected_story.json"
            metadata_path = root / "youtube_metadata.json"
            narration_path = root / "narration.txt"
            original = {
                "title": "Original episode title",
                "description": "contains AI\n\nOn Sports News Podcast, original description.",
                "tags": [f"tag {number}" for number in range(1, 13)],
            }
            revised = {
                "title": "Revised episode title",
                "description": "contains AI\n\nOn Sports News Podcast, improved description.",
                "tags": [f"revised tag {number}" for number in range(1, 13)],
            }
            story_path.write_text(json.dumps({
                "title": "A test topic",
                "summary": "A supplied summary.",
            }), encoding="utf-8")
            metadata_path.write_text(json.dumps(original), encoding="utf-8")
            narration_path.write_text("A short narration excerpt.", encoding="utf-8")

            with (
                patch.object(editorial_agents, "STORY_FILE", story_path),
                patch.object(editorial_agents, "METADATA_FILE", metadata_path),
                patch.object(editorial_agents, "NARRATION_FILE", narration_path),
                patch.object(editorial_agents, "METADATA_TEXT_FILE", root / "youtube_metadata.txt"),
                patch.object(editorial_agents, "OUTPUT_DIR", root),
                patch.object(editorial_agents, "_agent_enabled", return_value=True),
                patch.object(editorial_agents, "load_publication_terms", return_value=[]),
                patch.object(
                    editorial_agents,
                    "_call_reviewer",
                    side_effect=[
                        json.dumps({
                            "decision": "revision_required",
                            "issues": ["Improve the title wording."],
                            "metadata": revised,
                        }),
                        RuntimeError("Cloudflare unavailable"),
                    ],
                ),
                patch.dict(os.environ, {"PODCAST_NAME": "Sports News Podcast"}, clear=False),
            ):
                editorial_agents.run_metadata_editor()

            saved = json.loads(metadata_path.read_text(encoding="utf-8"))
            report = json.loads((root / "metadata_editor_report.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["title"], revised["title"])
            self.assertIn("improved description", saved["description"])
            self.assertEqual(report["approval_method"], "deterministic_validation")
            self.assertEqual(report["review_rounds"], 2)


    def test_metadata_editor_accepts_valid_package_after_two_unapproved_rounds(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            story_path = root / "selected_story.json"
            metadata_path = root / "youtube_metadata.json"
            narration_path = root / "narration.txt"
            candidate = {
                "title": "A source-grounded episode title",
                "description": "contains AI\n\nOn Sports News Podcast, this episode explains the subject.",
                "tags": [f"relevant topic tag {number}" for number in range(1, 13)],
            }
            story_path.write_text(json.dumps({
                "title": "A supplied topic",
                "summary": "A supplied, source-grounded summary.",
            }), encoding="utf-8")
            metadata_path.write_text(json.dumps(candidate), encoding="utf-8")
            narration_path.write_text("The episode discusses the supplied topic and its wider context.", encoding="utf-8")

            response = json.dumps({
                "decision": "revision_required",
                "issues": ["The reviewer requests a stylistic preference."],
                "metadata": candidate,
            })
            with (
                patch.object(editorial_agents, "STORY_FILE", story_path),
                patch.object(editorial_agents, "METADATA_FILE", metadata_path),
                patch.object(editorial_agents, "NARRATION_FILE", narration_path),
                patch.object(editorial_agents, "METADATA_TEXT_FILE", root / "youtube_metadata.txt"),
                patch.object(editorial_agents, "OUTPUT_DIR", root),
                patch.object(editorial_agents, "_agent_enabled", return_value=True),
                patch.object(editorial_agents, "load_publication_terms", return_value=[]),
                patch.object(editorial_agents, "_call_reviewer", return_value=response) as reviewer,
                patch.dict(os.environ, {"PODCAST_NAME": "Sports News Podcast"}, clear=False),
            ):
                editorial_agents.run_metadata_editor()

            saved = json.loads(metadata_path.read_text(encoding="utf-8"))
            report = json.loads((root / "metadata_editor_report.json").read_text(encoding="utf-8"))
            self.assertEqual(reviewer.call_count, editorial_agents.MAX_METADATA_REVIEW_ROUNDS)
            self.assertEqual(saved["title"], candidate["title"])
            self.assertEqual(report["approval_method"], "deterministic_validation")
            self.assertEqual(report["review_rounds"], editorial_agents.MAX_METADATA_REVIEW_ROUNDS)
            self.assertEqual(report["deterministic_validation"], "passed")

    def test_metadata_editor_builds_valid_fallback_if_original_metadata_is_invalid(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            story_path = root / "selected_story.json"
            metadata_path = root / "youtube_metadata.json"
            narration_path = root / "narration.txt"
            story_path.write_text(json.dumps({
                "title": "Local history of early printing",
                "summary": "The selected item covers the development of printing and its effect on public information.",
            }), encoding="utf-8")
            metadata_path.write_text(json.dumps({
                "title": "",
                "description": "",
                "tags": [],
            }), encoding="utf-8")
            narration_path.write_text(
                "The history of printing changed how information was shared. "
                "Printed materials helped ideas travel between communities. "
                "The episode considers the technology and its social consequences.",
                encoding="utf-8",
            )

            with (
                patch.object(editorial_agents, "STORY_FILE", story_path),
                patch.object(editorial_agents, "METADATA_FILE", metadata_path),
                patch.object(editorial_agents, "NARRATION_FILE", narration_path),
                patch.object(editorial_agents, "METADATA_TEXT_FILE", root / "youtube_metadata.txt"),
                patch.object(editorial_agents, "OUTPUT_DIR", root),
                patch.object(editorial_agents, "_agent_enabled", return_value=True),
                patch.object(editorial_agents, "load_publication_terms", return_value=[]),
                patch.object(editorial_agents, "_call_reviewer", side_effect=RuntimeError("Reviewer unavailable")),
                patch.dict(os.environ, {
                    "PODCAST_NAME": "General Podcast",
                    "PODCAST_CATEGORY": "Education",
                }, clear=False),
            ):
                editorial_agents.run_metadata_editor()

            saved = json.loads(metadata_path.read_text(encoding="utf-8"))
            report = json.loads((root / "metadata_editor_report.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["title"])
            self.assertLessEqual(len(saved["title"]), 100)
            self.assertTrue(saved["description"].startswith("contains AI\n\nOn General Podcast,"))
            self.assertIn("history of printing", saved["description"].casefold())
            self.assertGreaterEqual(len(saved["tags"]), 12)
            self.assertLessEqual(len(saved["tags"]), 20)
            self.assertEqual(report["approval_method"], "deterministic_fallback")
            with patch.dict(os.environ, {"PODCAST_NAME": "General Podcast"}, clear=False):
                self.assertEqual(editorial_agents._validate_metadata(saved, []), [])

    def test_reviewer_keeps_gemini_when_cloudflare_is_not_configured(self):
        with patch.dict(os.environ, {
            "GEMINI_API_KEY": "test-gemini-key",
            "CLOUDFLARE_WORKERS_AI_API_TOKEN": "",
            "CLOUDFLARE_WORKERS_AI_ACCOUNT_ID": "",
        }, clear=False), patch.object(
            editorial_agents,
            "provider_enabled_for_run",
            return_value=True,
        ), patch.object(
            editorial_agents,
            "generate_content_with_retry",
            return_value=SimpleNamespace(text='{"brief":"A valid brief."}'),
        ) as reviewer:
            editorial_agents._call_reviewer("repair prompt", 2)

        self.assertEqual(reviewer.call_args.kwargs["excluded_providers"], set())

    def test_topic_researcher_reprompts_after_invalid_json_and_accepts_optional_arrays(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            story_path = root / "selected_story.json"
            output_dir = root / "output"
            story_path.write_text(json.dumps({
                "title": "A test topic",
                "summary": "A short supplied summary.",
                "published_at": "2026-12-01",
            }), encoding="utf-8")

            with (
                patch.object(editorial_agents, "STORY_FILE", story_path),
                patch.object(editorial_agents, "OUTPUT_DIR", output_dir),
                patch.object(editorial_agents, "_agent_enabled", return_value=True),
                patch.object(editorial_agents, "load_publication_terms", return_value=[]),
                patch.object(editorial_agents, "_review_provider_is_available", return_value=True),
                patch.object(
                    editorial_agents,
                    "_call_reviewer",
                    side_effect=[
                        "not valid JSON",
                        json.dumps({"brief": "A concise source-grounded planning brief."}),
                    ],
                ) as reviewer,
            ):
                editorial_agents.run_topic_researcher()

            saved = json.loads(story_path.read_text(encoding="utf-8"))
            self.assertEqual(saved["editorial_research_brief"], "A concise source-grounded planning brief.")
            self.assertEqual(saved["editorial_research_supported_points"], [])
            self.assertEqual(saved["editorial_research_unknowns"], [])
            self.assertEqual(saved["editorial_research_questions"], [])
            self.assertNotIn("editorial_research_research_questions", saved)
            second_prompt = reviewer.call_args_list[1].args[0]
            self.assertIn("CORRECTION REQUIRED", second_prompt)
            self.assertIn("ValueError", second_prompt)

    def test_disabled_agent_is_skipped(self):
        settings = {
            "evidence_checker": {"enabled": False, "run_frequency": "per_episode"}
        }
        with patch.dict(os.environ, {
            "PODCASTI_EDITORIAL_AGENT_SETTINGS_JSON": json.dumps(settings),
            "PODCASTI_JOB_SOURCE": "manual",
        }, clear=False):
            self.assertFalse(editorial_agents._agent_enabled("evidence_checker"))

    def test_sentence_repair_changes_only_one_exact_unique_sentence(self):
        original = "The club scored 123 goals."
        sections = [f"First paragraph. {original}", "Second section remains unchanged."]
        updated, applied = editorial_agents._apply_sentence_replacements(
            sections,
            [{"original": original, "replacement": "The club scored one hundred and twenty-three goals."}],
        )
        self.assertEqual(applied, 1)
        self.assertIn("one hundred and twenty-three", updated[0])
        self.assertEqual(updated[1], sections[1])

    def test_sentence_repair_rejects_ambiguous_or_non_exact_text(self):
        sentence = "The match ended after 90 minutes."
        sections = [sentence, sentence]
        updated, applied = editorial_agents._apply_sentence_replacements(
            sections,
            [{"original": sentence, "replacement": "The match ended after ninety minutes."}],
        )
        self.assertEqual(applied, 0)
        self.assertEqual(updated, sections)

    def test_review_rejection_is_repaired_then_re_reviewed_until_approved(self):
        before = "The club scored 123 goals."
        after = "The club scored one hundred and twenty-three goals."
        responses = [
            json.dumps({
                "decision": "revision_required",
                "issues": ["Numeric digits are not TTS-safe."],
                "replacements": [{"original": before, "replacement": after}],
            }),
            json.dumps({"decision": "approved", "issues": [], "replacements": []}),
        ]
        progress = {"conclusion_completed": True}
        story = {"title": "A football story"}
        with patch.object(editorial_agents, "_call_reviewer", side_effect=responses) as reviewer, \
             patch.object(editorial_agents, "_save_narration"):
            result = editorial_agents._review_script_with_agent(
                "script_editor",
                story,
                [before],
                progress,
                [],
            )
        self.assertEqual(result, [after])
        self.assertEqual(reviewer.call_count, 2)


if __name__ == "__main__":
    unittest.main()
