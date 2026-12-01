"""Regression tests for advertising and affiliate story rejection."""

import unittest

from news_story_policy import is_promotional_story, promotional_story_reason


class PromotionalStoryPolicyTests(unittest.TestCase):
    def test_rejects_the_polymarket_style_promo_code_headline(self):
        story = {
            "title": "Buccaneers-Panthers odds, predictions: Use Polymarket promo code CBSSPORTS to get $25 bonus for NFL Week 12",
            "summary": "Use the code to receive a betting bonus.",
        }
        self.assertTrue(is_promotional_story(story))
        self.assertEqual(promotional_story_reason(story), "promotion_code")

    def test_rejects_sponsored_content_even_without_a_coupon_code(self):
        story = {
            "title": "Sponsored content: A partner's latest offer",
            "summary": "Learn more about the promoted service.",
        }
        self.assertEqual(
            promotional_story_reason(story),
            "sponsored_or_affiliate_content",
        )

    def test_rejects_a_cash_bonus_call_to_action(self):
        story = {
            "title": "Get $25 bonus for this weekend's game",
            "summary": "New customers can claim the cash bonus after signing up.",
        }
        self.assertTrue(is_promotional_story(story))

    def test_rejects_free_bet_and_deposit_promotions(self):
        story = {
            "title": "New customer welcome bonus and free bets",
            "summary": "A deposit match is available to eligible new accounts.",
        }
        self.assertTrue(is_promotional_story(story))

    def test_keeps_ordinary_match_previews_and_odds_analysis(self):
        story = {
            "title": "Buccaneers vs Panthers: odds, predictions and injury analysis",
            "summary": "A breakdown of the matchup, recent form and likely game plan.",
        }
        self.assertFalse(is_promotional_story(story))

    def test_keeps_editorial_discussion_of_advertising(self):
        story = {
            "title": "Sports leagues debate rules for betting advertising",
            "summary": "Officials are reviewing how sportsbooks market their services.",
        }
        self.assertFalse(is_promotional_story(story))

    def test_handles_missing_or_non_dictionary_story(self):
        self.assertFalse(is_promotional_story(None))
        self.assertFalse(is_promotional_story({}))
        self.assertFalse(is_promotional_story("not a story"))


if __name__ == "__main__":
    unittest.main()
