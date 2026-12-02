"""Unit tests for Natural Language Query Extraction and Web Research Enrichment."""

import unittest
from config import AgentConfig
from agent_brain import LocalAgentBrain, ActionStep
import win32_utils


class TestNLPQueryExtraction(unittest.TestCase):
    def setUp(self):
        self.config = AgentConfig()
        self.brain = LocalAgentBrain(self.config)

    def test_extract_clean_topic_strips_fillers_preserves_qualifiers(self):
        cases = [
            ("research cars for me", "cars"),
            ("accually research about cars for me and not just cars", "cars"),
            ("can you look into some information on how black holes work for me and tell me about it", "how black holes work"),
            ("can you find information regarding renewable energy for my essay", "renewable energy"),
            ("search the web for electric cars right now", "electric cars"),
            ("research about quantum computing please", "quantum computing"),
            ("look up fast cars in 2026", "fast cars in 2026"),
            ("can you please research and write about machine learning for me on google docs", "machine learning"),
            ("do some research on artificial intelligence if you can", "artificial intelligence"),
            ("tell me about quantum computing", "quantum computing"),
            ("give me some information about renewable energy", "renewable energy"),
            ("search for latest space discoveries on the internet please", "latest space discoveries"),
            ("look into how photosythesis works and tell me about it", "how photosythesis works"),
            ("research on cars and not just cars", "cars"),
            ("find out how nuclear fusion works please", "how nuclear fusion works"),
            ("find me facts about mars exploration", "mars exploration"),
        ]
        for prompt, expected in cases:
            with self.subTest(prompt=prompt):
                clean = self.brain.extract_clean_topic(prompt)
                self.assertEqual(clean, expected)

    def test_planner_routing(self):
        cases = [
            ("research cars for me", "research_topic", "cars"),
            ("accually research about cars for me and not just cars", "research_topic", "cars"),
            ("can you look into some information on how black holes work for me and tell me about it", "research_topic", "how black holes work"),
            ("can you find information regarding renewable energy for my essay", "research_topic", "renewable energy"),
            ("search the web for electric cars right now", "web_search", "electric cars"),
            ("look up fast cars in 2026", "web_search", "fast cars in 2026"),
            ("tell me about quantum computing", "research_topic", "quantum computing"),
            ("can you please research and write about machine learning for me on google docs", "write_with_me", "machine learning"),
        ]
        for prompt, expected_action, expected_query in cases:
            with self.subTest(prompt=prompt):
                steps, src = self.brain.plan(prompt)
                self.assertTrue(len(steps) >= 1)
                st = steps[0]
                self.assertEqual(st.action, expected_action)
                if expected_action == "research_topic":
                    self.assertEqual(st.params.get("query"), expected_query)
                elif expected_action == "web_search":
                    self.assertEqual(st.params.get("query"), expected_query)
                elif expected_action == "write_with_me":
                    self.assertEqual(st.params.get("topic"), expected_query)

    def test_generic_query_enrichment(self):
        self.assertEqual(win32_utils.enrich_research_query("cars"), "Car automobile")
        self.assertEqual(win32_utils.enrich_research_query("car"), "Car automobile")
        self.assertEqual(win32_utils.enrich_research_query("space"), "Outer space cosmos")
        # Non-generic queries remain untouched
        self.assertEqual(win32_utils.enrich_research_query("quantum computing"), "quantum computing")
        self.assertEqual(win32_utils.enrich_research_query("electric cars"), "electric cars")


if __name__ == "__main__":
    unittest.main()
