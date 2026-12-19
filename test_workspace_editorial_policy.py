"""Tests for private, per-workspace editorial preferences."""
import unittest

from workspace_editorial_policy import (
    excluded_feed_reason,
    excluded_story_reason,
    is_priority_politics_story,
    politics_is_priority,
    resolve_news_coverage_region,
)


PREFERENCES = (
    "Focus mainly on United States politics and general U.S. news. "
    "Never sports news or entertainment news."
)


class WorkspaceEditorialPolicyTests(unittest.TestCase):
    def test_empty_instructions_preserve_default_all_category_behaviour(self):
        feed = {"name": "ESPN - NBA", "url": "https://www.espn.com/espn/rss/nba/news"}
        story = {"title": "NBA playoffs begin tonight", "categories": ["Sports"]}
        self.assertIsNone(excluded_feed_reason(feed, ""))
        self.assertIsNone(excluded_story_reason(story, ""))
        self.assertFalse(is_priority_politics_story(story, ""))

    def test_workspace_excludes_dedicated_sports_feeds(self):
        feed = {
            "name": "ESPN - NBA",
            "url": "https://www.espn.com/espn/rss/nba/news",
            "sport": "Basketball",
        }
        self.assertEqual(excluded_feed_reason(feed, PREFERENCES), "sports_feed")

    def test_workspace_excludes_dedicated_entertainment_feeds(self):
        feed = {"name": "Variety - Entertainment", "url": "https://variety.com/feed/"}
        self.assertEqual(excluded_feed_reason(feed, PREFERENCES), "entertainment_feed")

    def test_workspace_keeps_general_us_news_feeds(self):
        feeds = [
            {"name": "Associated Press - U.S. News", "url": "https://apnews.com/hub/us-news"},
            {"name": "NPR - Politics", "url": "https://feeds.npr.org/1014/rss.xml"},
            {"name": "New York Times - U.S.", "url": "https://rss.nytimes.com/services/xml/rss/nyt/US.xml"},
        ]
        for feed in feeds:
            self.assertIsNone(excluded_feed_reason(feed, PREFERENCES), feed["name"])

    def test_workspace_rejects_sports_story_inside_a_general_news_feed(self):
        story = {"title": "NFL team announces new quarterback after draft", "categories": []}
        self.assertEqual(excluded_story_reason(story, PREFERENCES), "sports_story")

    def test_workspace_rejects_entertainment_story_inside_a_general_news_feed(self):
        story = {"title": "Hollywood actor announces new streaming series", "categories": ["Entertainment"]}
        self.assertEqual(excluded_story_reason(story, PREFERENCES), "entertainment_story")

    def test_workspace_keeps_political_and_general_us_stories(self):
        stories = [
            {"title": "U.S. Senate advances federal budget proposal"},
            {"title": "Severe winter storm disrupts travel across Ohio"},
            {"title": "Federal Reserve announces interest rate decision"},
        ]
        for story in stories:
            self.assertIsNone(excluded_story_reason(story, PREFERENCES), story["title"])

    def test_politics_first_preference_prioritizes_political_stories(self):
        political = {"title": "Congress advances immigration legislation"}
        general = {"title": "Severe weather threatens communities in Texas"}
        self.assertTrue(politics_is_priority(PREFERENCES))
        self.assertTrue(is_priority_politics_story(political, PREFERENCES))
        self.assertFalse(is_priority_politics_story(general, PREFERENCES))

    def test_us_instruction_sets_us_region_only_when_configured_region_is_global(self):
        self.assertEqual(resolve_news_coverage_region("global", PREFERENCES), "US")
        self.assertEqual(resolve_news_coverage_region("KE", PREFERENCES), "KE")

    def test_unrelated_instructions_do_not_trigger_topic_exclusions(self):
        instructions = "Use a calm, conversational voice and explain technical subjects clearly."
        self.assertFalse(politics_is_priority(instructions))
        self.assertIsNone(excluded_feed_reason(
            {"name": "ESPN - NBA", "url": "https://www.espn.com/espn/rss/nba/news"},
            instructions,
        ))


if __name__ == "__main__":
    unittest.main()
