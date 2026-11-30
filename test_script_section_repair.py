""""Tests for targeted repair prompts used when podcast sections fail validation."""
import unittest

from script_section_repair import (
    build_section_repair_prompt,
    is_numbers_only_repair,
    number_only_repair_preserves_text,
)


class ScriptSectionRepairPromptTests(unittest.TestCase):
    def test_prompt_preserves_draft_and_requests_minimal_repairs(self):
        draft = (
            "The club confirmed the transfer on Monday. "
            "The BBC reported that the player signed a three-year agreement."
        )
        prompt = build_section_repair_prompt(
            section_instructions="Write an informative sports podcast section.",
            rejected_draft=draft,
            validation_problems=[
                "an uppercase acronym or initialism was found",
                "one or more external publication or source-feed names were found",
            ],
            previous_provider="Groq",
            publication_mentions=["BBC"],
            acronyms=["BBC"],
        )

        self.assertIn(draft, prompt)
        self.assertIn("TARGETED SECTION REPAIR", prompt)
        self.assertIn("Make the smallest possible changes", prompt)
        self.assertIn("not replace it with a new section", prompt.lower())
        self.assertIn("forbidden source-name matches", prompt)
        repair_instructions = prompt.split("EXISTING SECTION DRAFT", 1)[0]
        self.assertNotIn("BBC", repair_instructions)
        self.assertIn("BBC", prompt.split("BEGIN REJECTED DRAFT", 1)[1])
        self.assertIn("uppercase abbreviations", prompt)
        self.assertIn("preserve", prompt.lower())

    def test_numbers_only_error_gets_a_strict_numbers_only_prompt(self):
        draft = "The club won 3-1 on 2026-11-30 after a strong second half."
        prompt = build_section_repair_prompt(
            section_instructions="Write an informative sports podcast section.",
            rejected_draft=draft,
            validation_problems=[
                "numeric digits were found instead of spoken number wording"
            ],
        )

        self.assertIn(draft, prompt)
        self.assertIn("REPAIR MODE: NUMBERS ONLY", prompt)
        self.assertIn("Make ONLY these edits", prompt)
        self.assertIn("Keep every character outside the numeric expressions exactly", prompt)
        self.assertIn("Do not improve, polish, paraphrase, shorten, expand", prompt)
        self.assertIn("change only that score", prompt)

    def test_numbers_only_repair_is_classified_only_when_it_is_the_single_problem(self):
        self.assertTrue(is_numbers_only_repair([
            "numeric digits were found instead of spoken number wording"
        ]))
        self.assertFalse(is_numbers_only_repair([
            "numeric digits were found instead of spoken number wording",
            "an uppercase acronym or initialism was found",
        ]))
        self.assertFalse(is_numbers_only_repair(["an uppercase acronym or initialism was found"]))

    def test_numbers_only_guard_allows_number_replacements_and_preserves_everything_else(self):
        original = "The club won 3-1 on 2026-11-30 after a strong second half."
        repaired = "The club won three to one on November thirtieth, twenty twenty-six after a strong second half."
        self.assertTrue(number_only_repair_preserves_text(original, repaired))

    def test_numbers_only_guard_rejects_rewrites_outside_the_numbers(self):
        original = "The club won 3-1 after a strong second half."
        rewritten = "The team secured a three to one victory after dominating play."
        self.assertFalse(number_only_repair_preserves_text(original, rewritten))

    def test_numbers_only_guard_rejects_empty_or_still_numeric_replacements(self):
        self.assertFalse(number_only_repair_preserves_text("3", ""))
        self.assertFalse(number_only_repair_preserves_text("3", "4"))
        self.assertFalse(number_only_repair_preserves_text("3", " "))

    def test_prompt_rejects_missing_draft_or_validation_reasons(self):
        with self.assertRaises(ValueError):
            build_section_repair_prompt(
                section_instructions="Section instructions",
                rejected_draft="Draft text",
                validation_problems=[],
            )
        with self.assertRaises(ValueError):
            build_section_repair_prompt(
                section_instructions="Section instructions",
                rejected_draft=" ",
                validation_problems=["an acronym was found"],
            )

    def test_prompt_can_repair_without_detected_publication_or_acronym_list(self):
        prompt = build_section_repair_prompt(
            section_instructions="Write a podcast section.",
            rejected_draft="The result was 3-1.",
            validation_problems=["numeric digits were found instead of spoken number wording"],
        )
        self.assertIn("forbidden source-name matches", prompt)
        self.assertIn("uppercase abbreviations", prompt)
        self.assertIn("REPAIR MODE: NUMBERS ONLY", prompt)


if __name__ == "__main__":
    unittest.main()
