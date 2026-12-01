"""Regression tests for podcast-name branding in generated descriptions."""
import unittest

from podcast_description import ensure_podcast_name_reference


class PodcastDescriptionTests(unittest.TestCase):
    def test_replaces_generic_my_podcast_intro_with_exact_show_name(self):
        result = ensure_podcast_name_reference(
            "In this episode of my podcast, we examine the latest developments.",
            "The Daily Brief",
        )
        self.assertEqual(
            result,
            "In this episode of The Daily Brief, we examine the latest developments.",
        )

    def test_replaces_generic_show_references(self):
        result = ensure_podcast_name_reference(
            "Welcome back to our show. We explain the key details.",
            "The Daily Brief",
        )
        self.assertIn("Welcome back to The Daily Brief.", result)
        self.assertNotIn("our show", result.lower())

    def test_adds_exact_brand_when_model_omits_it(self):
        result = ensure_podcast_name_reference(
            "The report describes a major change and why it matters.",
            "The Daily Brief",
        )
        self.assertTrue(result.startswith("On The Daily Brief,"))
        self.assertIn("The report describes", result)

    def test_does_not_duplicate_brand_when_already_in_opening_sentence(self):
        source = "On The Daily Brief, we unpack the story and its wider impact."
        self.assertEqual(ensure_podcast_name_reference(source, "The Daily Brief"), source)

    def test_empty_description_gets_branded_fallback(self):
        self.assertEqual(
            ensure_podcast_name_reference("", "The Daily Brief"),
            "On The Daily Brief, we explore this episode's subject and why it matters.",
        )

    def test_preserves_paragraph_breaks(self):
        result = ensure_podcast_name_reference(
            "On this podcast, we explain the decision.\\n\\nHere is more context.",
            "The Daily Brief",
        )
        self.assertIn("On The Daily Brief, we explain the decision.", result)
        self.assertIn("\\n\\nHere is more context.", result)


if __name__ == "__main__":
    unittest.main()
