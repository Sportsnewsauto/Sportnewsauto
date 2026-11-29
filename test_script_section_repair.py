"""Tests for targeted repair prompts used when podcast sections fail validation."""
import unittest

from script_section_repair import build_section_repair_prompt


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
        self.assertIn("do not replace it with a new section", prompt.lower())
        self.assertIn("Publication/source names to remove: BBC", prompt)
        self.assertIn("Acronyms or initialisms to expand: BBC", prompt)
        self.assertIn("preserve", prompt.lower())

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
        self.assertIn("Identify and remove any publication/source names", prompt)
        self.assertIn("Identify and expand any remaining acronyms", prompt)
        self.assertIn("Spell every numeric digit in words", prompt)


if __name__ == "__main__":
    unittest.main()
