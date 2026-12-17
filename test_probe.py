import unittest

from single_agent import handle
from store import AGENTS, Store
from trial import QUESTIONS


class ProbeTests(unittest.TestCase):
    def test_probe_scope_and_receipt(self):
        for role in AGENTS:
            dest = "muse" if role != "muse" else "dots"
            db = Store(":memory:")
            self.addCleanup(db.close)

            class Echo:
                def act(self, task, action, answer=""):
                    return db.act(dest, task["id"], task["version"], action, answer)

            def step():
                return handle(db, Echo(), role, dest, "CHECK")

            db.create(role, dest, QUESTIONS["270"], "wrong")
            self.assertEqual(step(), "waiting")
            accepted = db.create(role, dest, QUESTIONS["275"], "valid")
            self.assertEqual(step(), "replied")
            self.assertEqual(step(), "replied")
            self.assertIn("CHECK", db.tasks(role)[0]["answer"])
            self.assertEqual(db.tasks(role)[1]["state"], "pending")
            db.act(role, accepted["id"], 3, "ack")
            self.assertEqual(step(), "ack")
            t = db.create(role, dest, QUESTIONS["275"], "cancelled")
            db.act(role, t["id"], 1, "resolve")
            self.assertEqual(step(), "stopped")
