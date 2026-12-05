import unittest

from podcast_policy import find_publication_mentions, load_publication_terms


class PublicationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.config = {
            "rss_feeds": [
                {
                    "name": "The Daily Beacon",
                    "url": "https://www.dailybeacon.example/rss.xml",
                },
                {
                    "name": "BBC Sport",
                    "url": "https://feeds.bbc.co.uk/sport/rss.xml",
                },
                {
                    "name": "Sports",
                    "url": "https://sports.example.org/feed.xml",
                },
            ]
        }

    def test_loads_all_configured_feed_names_and_domains(self):
        terms = load_publication_terms(config=self.config)
        self.assertIn("the daily beacon", terms)
        self.assertIn("dailybeacon.example", terms)
        self.assertIn("dailybeacon", terms)
        self.assertIn("bbc sport", terms)
        self.assertIn("bbc.co.uk", terms)
        self.assertIn("bbc", terms)

    def test_adds_selected_story_source_and_article_domain(self):
        terms = load_publication_terms(
            story={
                "source": "The Evening Ledger",
                "url": "https://www.eveningledger.example/story/123",
            },
            config=self.config,
        )
        self.assertIn("the evening ledger", terms)
        self.assertIn("eveningledger", terms)

    def test_finds_outlet_names_case_insensitively(self):
        terms = load_publication_terms(config=self.config)
        text = "The report appeared on BBC Sport before the match."
        self.assertEqual(find_publication_mentions(text, terms), ["BBC Sport"])

    def test_matches_whole_names_not_embedded_words(self):
        terms = ["The Daily Beacon"]
        self.assertEqual(find_publication_mentions("A bright beacon is visible daily.", terms), [])
        self.assertEqual(find_publication_mentions("The Daily Beacon covered it.", terms), ["The Daily Beacon"])

    def test_sports_league_acronyms_are_not_false_positive_publisher_terms(self):
        config = {
            "rss_feeds": [
                {
                    "name": "ESPN - MLB",
                    "url": "https://www.espn.com/espn/rss/mlb/news",
                },
                {
                    "name": "MLB - Official News",
                    "url": "https://www.mlb.com/feeds/news/rss.xml",
                },
            ]
        }

        terms = load_publication_terms(config=config)

        # Keep actual publisher identifiers and the exact MLB domain blocked.
        self.assertIn("espn", terms)
        self.assertIn("espn.com", terms)
        self.assertIn("mlb.com", terms)

        # But do not reject ordinary mentions of the league abbreviation.
        self.assertNotIn("mlb", terms)
        self.assertEqual(find_publication_mentions("The MLB season is underway.", terms), [])
        self.assertEqual(find_publication_mentions("ESPN previewed the game.", terms), ["ESPN"])
        self.assertEqual(find_publication_mentions("More details at mlb.com.", terms), ["mlb.com"])

    def test_ignores_generic_feed_labels(self):
        terms = load_publication_terms(config=self.config)
        self.assertNotIn("sports", terms)


if __name__ == "__main__":
    unittest.main()
