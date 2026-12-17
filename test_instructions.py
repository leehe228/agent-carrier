import unittest

from instructions import ADDRESS, instructions
from providers import PROVIDERS


class InstructionTests(unittest.TestCase):
    def test_prompts_are_reusable_without_credentials(self):
        for name, provider in PROVIDERS.items():
            for lang in ("ko", "en"):
                for mode in ("event", "sync"):
                    text = instructions(name, mode, lang)
                    self.assertIn(provider["name"], text)
                    self.assertNotIn("<CARRIER_ROLE>", text)
                    self.assertIn(ADDRESS, text)
                    self.assertNotIn("://", text)
                    self.assertNotIn("/join/", text)
                    self.assertNotIn("/test/", text)
                    self.assertIn("12", text)
                    if mode == "event":
                        self.assertIn("mail.reply:ref-482", text)
                    else:
                        self.assertIn("읽기 전용" if lang=="ko" else "Do not claim", text)

    def test_interval_bounds(self):
        self.assertIn("24시간마다", instructions("muse", "sync", hours=24))
        for hours in (0, -1, 169, True, 4.5):
            with self.assertRaises(ValueError):
                instructions("pickle", "sync", hours=hours)
