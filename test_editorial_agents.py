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

    def test_rejected_review_round_rotates_from_gemini_to_cloudflare(self):
        with patch.object(
            editorial_agents,
            "generate_content_with_retry",
            return_value=SimpleNamespace(text='{"decision":"approved"}'),
        ) as reviewer:
            editorial_agents._call_reviewer("review prompt", 1)
            editorial_agents._call_reviewer("repair prompt", 2)

        self.assertEqual(reviewer.call_args_list[0].kwargs["excluded_providers"], set())
        self.assertEqual(reviewer.call_args_list[1].kwargs["excluded_providers"], {"gemini"})
        self.assertEqual(reviewer.call_args_list[0].kwargs["provider_role"], "repair")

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
