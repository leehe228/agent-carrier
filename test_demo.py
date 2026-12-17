"""Verify both the terminal output and the changes made by the offline examples."""

import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import demo
from store import Store


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)

    def capture(self, scene, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            scene(*args)
        return output.getvalue()

    def test_only_the_return_ticket_remains(self):
        log = self.capture(demo.train, self.store)
        self.assertIn("Pickle: Still needed: Busan to Seoul (return)\n", log)
        self.assertEqual(
            [(t["question"], t["state"], t["acked"]) for t in self.store.tasks("pickle")],
            [
                ("Busan to Seoul (return)", "pending", []),
                ("Seoul to Busan (outbound)", "resolved", ["pickle"]),
            ],
        )

    def test_stock_round_trip(self):
        log = self.capture(demo.stock, self.store)
        self.assertIn("Muse -> Dots: In stock", log)
        self.assertEqual(
            [(e["actor"], e["action"]) for e in reversed(self.store.events())],
            [("dots", "create"), ("muse", "accept"), ("muse", "reply"), ("dots", "ack")],
        )
        self.assertEqual(self.store.tasks("dots")[0]["answer"], "In stock")

    def test_memory_scope(self):
        log = self.capture(demo.memory, self.store)
        for agent in ("dots", "duet"):
            self.assertEqual(self.store.memories(agent)[0]["value"], "Window")
            self.assertIn(f"{agent.title()}: Train seat = Window", log)
        for agent in ("muse", "pickle"):
            self.assertEqual(self.store.memories(agent), [])
            self.assertIn(f"{agent.title()}: No shared notes", log)

    def test_duplicate_email_trigger(self):
        key = "mail.reply:ref-482"
        log = self.capture(demo.mail, self.store)
        self.assertIn("no email sent", log)
        self.assertIn("Dots: Skipping the same reply.", log)
        self.assertEqual(log.count("Simulating one reply."), 1)
        self.assertIn("Dots at the next scheduled check: done.", log)
        final = self.store.claim_status("dots", key)
        self.assertEqual((final["holder"], final["state"]), ("pickle", "done"))
        self.assertNotIn("Simulating one reply.", self.capture(demo.mail, self.store))
        self.assertEqual(self.store.claims("owner"), [final])

    def test_recheck_stops_a_stale_mail_trigger(self):
        check = self.store.check_claim

        def reacquire(actor, key, version):
            first = self.store.claim_status(actor, key)
            self.store.finish_claim("owner", key, first["version"], "release")
            self.store.claim(actor, key)
            return check(actor, key, version)

        with patch.object(self.store, "check_claim", side_effect=reacquire):
            log = self.capture(demo.mail, self.store)
        self.assertIn("Stopping before the reply.", log)
        self.assertNotIn("Simulating one reply.", log)
        self.assertEqual(self.store.claims("owner")[0]["state"], "working")

    def test_offline_replay(self):
        with patch("demo.Store", wraps=Store) as factory, patch(
            "socket.socket", side_effect=AssertionError("Unexpected network access")
        ):
            first = self.capture(demo.main)
            factory.assert_called_once_with(":memory:")
            self.assertIn("Local simulation", first)
            self.assertIn("No live agent calls", first)
            self.assertIn("mail.reply:ref-482", first)
            self.assertEqual(first, self.capture(demo.main))


if __name__ == "__main__":
    unittest.main()
