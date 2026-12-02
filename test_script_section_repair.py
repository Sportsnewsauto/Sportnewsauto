""""Tests for targeted repair prompts used when podcast sections fail validation."""
import unittest

from script_section_repair import (
    apply_sentence_repair_response,
    apply_token_repair_response,
    apply_token_repair_response_partial,
    build_section_repair_prompt,
    build_sentence_repair_prompt,
    build_token_repair_prompt,
    find_sentence_repair_targets,
    find_token_repair_targets,
    is_numbers_only_repair,
    number_only_repair_preserves_text,
    parse_sentence_repair_response,
    repair_publication_mentions_locally,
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



    def test_repairs_only_sentences_with_current_validation_failures(self):
        draft = (
            "The team won 3-1. "
            "The BBC reported the CEO's decision. "
            "The next match is tomorrow."
        )
        problems = [
            "numeric digits were found instead of spoken number wording",
            "an uppercase acronym or initialism was found",
            "one or more external publication or source-feed names were found",
        ]
        targets = find_sentence_repair_targets(draft, problems, ["BBC"])

        self.assertEqual(len(targets), 2)
        self.assertEqual(targets[0]["original"], "The team won 3-1.")
        self.assertNotIn("BBC", targets[1]["prompt_text"])
        self.assertIn("[external source name removed]", targets[1]["prompt_text"])
        self.assertIn("CEO", targets[1]["prompt_text"])
        self.assertEqual(targets[0]["issues"], ["numeric wording"])
        self.assertIn("uppercase abbreviation or initialism", targets[1]["issues"])

    def test_sentence_repair_splices_only_flagged_sentences(self):
        draft = (
            "The team won 3-1. "
            "The BBC reported the CEO's decision. "
            "The next match is tomorrow."
        )
        problems = [
            "numeric digits were found instead of spoken number wording",
            "an uppercase acronym or initialism was found",
            "one or more external publication or source-feed names were found",
        ]
        targets = find_sentence_repair_targets(draft, problems, ["BBC"])
        repaired = apply_sentence_repair_response(
            draft,
            targets,
            '["The team won three to one.", "The decision was confirmed."]',
        )

        self.assertEqual(
            repaired,
            "The team won three to one. "
            "The decision was confirmed. "
            "The next match is tomorrow.",
        )

    def test_repair_prompt_contains_only_affected_sentences_and_requests_json(self):
        draft = "The BBC reported a result. The team trained today."
        targets = find_sentence_repair_targets(
            draft,
            ["one or more external publication or source-feed names were found"],
            ["BBC"],
        )
        prompt = build_sentence_repair_prompt(
            targets=targets,
            validation_problems=[
                "one or more external publication or source-feed names were found"
            ],
            previous_provider="Groq",
        )

        self.assertIn("Return one valid JSON array", prompt)
        self.assertIn("[external source name removed]", prompt)
        self.assertNotIn("The team trained today.", prompt)
        self.assertNotIn("BBC", prompt)

    def test_sentence_repair_response_rejects_bad_shape_and_unrepaired_placeholder(self):
        with self.assertRaises(ValueError):
            parse_sentence_repair_response("Not JSON", 1)
        with self.assertRaises(ValueError):
            parse_sentence_repair_response('["one", "two"]', 1)
        with self.assertRaises(ValueError):
            parse_sentence_repair_response(
                '["The [external source name removed] reported it."]',
                1,
            )


    def test_token_targets_are_exact_spans_not_sentence_replacements(self):
        draft = "The US team won 3-1 after a difficult match."
        targets = find_token_repair_targets(
            draft,
            [
                "an uppercase acronym or initialism was found",
                "numeric digits were found instead of spoken number wording",
            ],
        )

        self.assertEqual([target["original"] for target in targets], ["US", "3-1"])
        self.assertEqual([target["kind"] for target in targets], ["acronym", "number"])
        self.assertTrue(all("original" in target for target in targets))
        self.assertTrue(all("The US team won 3-1 after a difficult match." != target["prompt_target"] for target in targets))
        self.assertEqual(draft[int(targets[0]["start"]):int(targets[0]["end"])], "US")
        self.assertEqual(draft[int(targets[1]["start"]):int(targets[1]["end"])], "3-1")

    def test_token_repair_prompt_contains_only_targets_and_nearby_word_context(self):
        draft = (
            "The club confirmed the result. The US team won 3-1 after a difficult match. "
            "The next fixture takes place tomorrow."
        )
        targets = find_token_repair_targets(
            draft,
            [
                "an uppercase acronym or initialism was found",
                "numeric digits were found instead of spoken number wording",
            ],
        )
        prompt = build_token_repair_prompt(
            targets=targets,
            validation_problems=[
                "an uppercase acronym or initialism was found",
                "numeric digits were found instead of spoken number wording",
            ],
            previous_provider="Groq",
        )

        self.assertIn('"exact_token_to_replace": "US"', prompt)
        self.assertIn('"exact_token_to_replace": "3-1"', prompt)
        self.assertIn("Do not return the sentence, paragraph, section, or full script.", prompt)
        self.assertNotIn("The club confirmed the result.", prompt)
        self.assertNotIn("The next fixture takes place tomorrow.", prompt)

    def test_token_repair_splices_only_flagged_tokens_and_preserves_every_other_character(self):
        draft = "The US team won 3-1 after a difficult match."
        targets = find_token_repair_targets(
            draft,
            [
                "an uppercase acronym or initialism was found",
                "numeric digits were found instead of spoken number wording",
            ],
        )
        repaired = apply_token_repair_response(
            draft,
            targets,
            '["United States", "three to one"]',
        )

        self.assertEqual(
            repaired,
            "The United States team won three to one after a difficult match.",
        )

    def test_token_repair_rejects_replacements_that_retain_the_reported_error(self):
        draft = "The US team won 3-1."
        number_targets = find_token_repair_targets(
            draft,
            ["numeric digits were found instead of spoken number wording"],
        )
        with self.assertRaisesRegex(ValueError, "spoken words"):
            apply_token_repair_response(draft, number_targets, '["3-1"]')

        acronym_targets = find_token_repair_targets(
            draft,
            ["an uppercase acronym or initialism was found"],
        )
        with self.assertRaisesRegex(ValueError, "not another acronym"):
            apply_token_repair_response(draft, acronym_targets, '["USA"]')

    def test_partial_token_repair_keeps_valid_fixes_and_returns_only_failed_tokens(self):
        draft = "The US team won 3-1 and scored 2 goals."
        problems = [
            "an uppercase acronym or initialism was found",
            "numeric digits were found instead of spoken number wording",
        ]
        targets = find_token_repair_targets(draft, problems)
        repaired, failed = apply_token_repair_response_partial(
            draft,
            targets,
            '["United States", "3-1", "two"]',
        )

        self.assertEqual(
            repaired,
            "The United States team won 3-1 and scored two goals.",
        )
        self.assertEqual([item["original"] for item in failed], ["3-1"])
        remaining = find_token_repair_targets(repaired, problems)
        self.assertEqual([item["original"] for item in remaining], ["3-1"])

    def test_partial_token_repair_does_not_apply_ambiguous_or_malformed_batches(self):
        draft = "The US team won 3-1."
        targets = find_token_repair_targets(
            draft,
            [
                "an uppercase acronym or initialism was found",
                "numeric digits were found instead of spoken number wording",
            ],
        )
        with self.assertRaisesRegex(ValueError, "wrong number"):
            apply_token_repair_response_partial(
                draft,
                targets,
                '["United States"]',
            )

    def test_token_patch_rejects_a_full_sentence_in_place_of_one_token(self):
        draft = "The US team won today."
        targets = find_token_repair_targets(
            draft,
            ["an uppercase acronym or initialism was found"],
        )
        with self.assertRaisesRegex(ValueError, "phrase or sentence"):
            apply_token_repair_response(
                draft,
                targets,
                '["The United States team won today."]',
            )

    def test_publication_token_is_masked_and_only_its_span_is_replaced(self):
        draft = "A short reference to BBC appeared in the supplied notes."
        targets = find_token_repair_targets(
            draft,
            ["one or more external publication or source-feed names were found"],
            ["BBC"],
        )
        prompt = build_token_repair_prompt(
            targets=targets,
            validation_problems=[
                "one or more external publication or source-feed names were found"
            ],
        )
        self.assertNotIn("BBC", prompt)
        self.assertIn("[masked publication name]", prompt)

        repaired = apply_token_repair_response(
            draft,
            targets,
            '["a news outlet"]',
            ["BBC"],
        )
        self.assertEqual(
            repaired,
            "A short reference to a news outlet appeared in the supplied notes.",
        )

    def test_token_target_list_only_includes_error_types_reported_by_validator(self):
        draft = "The US team won 3-1."
        targets = find_token_repair_targets(
            draft,
            ["numeric digits were found instead of spoken number wording"],
        )
        self.assertEqual([target["original"] for target in targets], ["3-1"])

    def test_locally_neutralizes_source_as_reporting_subject(self):
        original = "The New York Post reported that she was arrested."
        self.assertEqual(
            repair_publication_mentions_locally(original, ["New York Post"]),
            "The report says that she was arrested.",
        )

    def test_locally_removes_source_lead_in_without_changing_fact(self):
        original = "According to The New York Post, she was arrested."
        self.assertEqual(
            repair_publication_mentions_locally(original, ["New York Post"]),
            "She was arrested.",
        )

    def test_locally_removes_trailing_source_attribution(self):
        original = "She was arrested, the New York Post reported."
        self.assertEqual(
            repair_publication_mentions_locally(original, ["New York Post"]),
            "She was arrested.",
        )

    def test_locally_removes_domain_attribution_and_preserves_other_sentences(self):
        original = (
            "She was arrested, according to nypost.com. "
            "Investigators continued the search overnight."
        )
        self.assertEqual(
            repair_publication_mentions_locally(original, ["nypost.com"]),
            "She was arrested. Investigators continued the search overnight.",
        )

    def test_local_source_cleanup_does_not_change_unaffected_sentences(self):
        original = "The New York Post reported that the arrest occurred. The court date remains unknown."
        repaired = repair_publication_mentions_locally(original, ["New York Post"])
        self.assertEqual(
            repaired,
            "The report says that the arrest occurred. The court date remains unknown.",
        )


if __name__ == "__main__":
    unittest.main()
