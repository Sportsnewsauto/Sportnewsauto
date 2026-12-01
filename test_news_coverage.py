"""Tests for workspace news coverage-region filtering."""
import unittest

from news_coverage import normalize_region, story_matches_region, story_region_scores


class NewsCoverageTests(unittest.TestCase):
    def test_global_region_does_not_filter_stories(self):
        story = {"title": "Kenyan officials announce new policy", "summary": "Nairobi event"}
        self.assertTrue(story_matches_region(story, "global"))
        self.assertTrue(story_matches_region(story, None))

    def test_us_headline_is_accepted(self):
        story = {
            "title": "United States Senate advances federal budget bill",
            "summary": "The measure now moves to the House of Representatives.",
        }
        self.assertTrue(story_matches_region(story, "US"))

    def test_kenyan_headline_is_rejected_for_us_coverage(self):
        story = {
            "title": "Kenyan government announces new transport policy",
            "summary": "Officials in Nairobi outlined the plan.",
        }
        self.assertFalse(story_matches_region(story, "US"))

    def test_incidental_us_reference_does_not_override_kenyan_story(self):
        story = {
            "title": "Kenya announces a new national infrastructure programme",
            "summary": "The programme includes equipment purchased from a United States supplier.",
        }
        self.assertFalse(story_matches_region(story, "US"))

    def test_us_headline_wins_over_incidental_foreign_reference(self):
        story = {
            "title": "California lawmakers pass a new housing measure",
            "summary": "The proposal also drew comparisons with housing policy in Kenya.",
        }
        self.assertTrue(story_matches_region(story, "US"))

    def test_supported_region_aliases_normalize(self):
        self.assertEqual(normalize_region("United States"), "US")
        self.assertEqual(normalize_region("Kenya"), "KE")
        self.assertEqual(normalize_region("United Kingdom"), "GB")
        self.assertEqual(normalize_region("unknown region"), "global")

    def test_non_us_region_can_be_selected(self):
        story = {"title": "Kenya's government unveils a new public transport plan"}
        self.assertTrue(story_matches_region(story, "KE"))
        self.assertFalse(story_matches_region(story, "GB"))

    def test_ambiguous_global_story_is_skipped_for_us_region(self):
        story = {
            "title": "Technology shares rise after major trading session",
            "summary": "Investors responded to a series of global market developments.",
        }
        self.assertFalse(story_matches_region(story, "US"))

    def test_scoring_exposes_competing_location_signal(self):
        story = {
            "title": "Kenyan leaders meet in Nairobi",
            "summary": "The United States also commented on the talks.",
        }
        target, competitor = story_region_scores(story, "US")
        self.assertLess(target, competitor)


if __name__ == "__main__":
    unittest.main()
