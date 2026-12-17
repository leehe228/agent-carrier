import itertools
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from store import AGENTS, Conflict, Forbidden, Invalid, Store


class StoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "carrier.sqlite")
        self.s = self.open_store()

    def open_store(self):
        instance = Store(self.path)
        self.addCleanup(instance.close)
        return instance

    def test_all_twelve_directions(self):
        for sender, recipient in itertools.permutations(AGENTS, 2):
            with self.subTest(sender=sender, recipient=recipient):
                req = self.s.create(sender, recipient, "테스트 · 검정 275", recipient)
                tid = req["id"]
                self.assertEqual(req["version"], 1)
                self.assertNotIn("request_key", req)
                self.assertEqual(self.s.tasks(recipient)[0], req)
                self.assertEqual(self.s.tasks(sender)[0], req)
                self.assertEqual(self.s.act(recipient, tid, 1, "ack")["acked"], [recipient])
                active = self.s.act(recipient, tid, 1, "accept")
                self.assertEqual(active["acked"], [])
                self.assertEqual(active["state"], "accepted")
                reply = self.s.act(recipient, tid, 2, "reply", "재고 있음")
                self.assertEqual(reply["state"], "replied")
                self.assertEqual(self.s.tasks(sender)[0]["answer"], "재고 있음")
                for _ in range(2):
                    seen = self.s.act(sender, tid, 3, "ack")
                    self.assertEqual(seen["acked"], [sender])
                events = [e for e in self.s.events() if e["task_id"] == tid]
                self.assertEqual(
                    [(e["action"], e["version"]) for e in reversed(events)],
                    [("create", 1), ("ack", 1), ("accept", 2), ("reply", 3), ("ack", 3)],
                )
        self.assertEqual(len(self.s.tasks()), 12)
        for agent in AGENTS:
            self.assertEqual(len(self.s.tasks(agent)), 6)
            self.assertEqual(len(self.s.events(agent)), 30)
        self.assertEqual(self.open_store().tasks(), self.s.tasks())

    def test_auth_and_visibility(self):
        req = self.s.create("dots", "pickle", "private", "key")
        self.assertFalse(self.s.tasks("muse"))
        self.assertFalse(self.s.events("muse"))
        with self.assertRaises(Forbidden):
            self.s.tasks("unknown")
        for agent, action in (
            ("muse", "ack"),
            ("muse", "resolve"),
            ("pickle", "cancel"),
            ("dots", "accept"),
            ("dots", "reply"),
            ("dots", "reject"),
            ("owner", "ack"),
            ("owner", "accept"),
        ):
            with self.assertRaises(Forbidden):
                self.s.act(agent, req["id"], 1, action, "oops")
        self.assertEqual(self.s.tasks(), [req])
        self.assertEqual(len(self.s.events()), 1)

    def test_bad_payloads(self):
        for agent in ("owner", "unknown", None):
            with self.assertRaises(Forbidden):
                self.s.create("dots", agent, "question", "key")
        for args in (
            ("dots", "q", "key"),
            ("duet", "  ", "key"),
            ("muse", "q", ""),
            ("muse", "q" * 2001, "key"),
            ("duet", "q", "key", 0),
            ("duet", "q", "key", 1.5),
        ):
            with self.assertRaises(Invalid):
                self.s.create("dots", *args)
        task = self.s.create("dots", "pickle", "virtual", "key")
        tid = task["id"]
        with self.assertRaises(Conflict):
            self.s.act("pickle", tid, 1, "reply", "skip accept")
        self.s.act("pickle", tid, 1, "accept")
        for args in ((tid, 2, "unsupported"), (tid, -1, "ack"), (tid, 2, "reply", "  ")):
            with self.assertRaises(Invalid):
                self.s.act("pickle", *args)
        self.assertEqual(self.s.tasks()[0]["version"], 2)

    def test_expiry_at_deadline_and_idempotency(self):
        with patch("store.time.time", return_value=100):
            req = self.s.create("dots", "muse", "q", "key", ttl=30)
            self.s.act("muse", req["id"], 1, "accept")
            self.s.create("duet", "pickle", "q2", "key", ttl=30)
        with patch("store.time.time", return_value=130):
            with self.assertRaises(Conflict):
                self.s.act("muse", req["id"], 2, "reply", "too late")
            replay = self.s.create("dots", "muse", "q", "key", ttl=30)
            self.assertEqual(
                (replay["state"], replay["version"], replay["updated"]), ("expired", 3, 130)
            )
            self.assertEqual([t["state"] for t in self.s.tasks()], ["expired", "expired"])
            self.assertEqual(len([e for e in self.s.events() if e["action"] == "expire"]), 2)
            for args in (
                ("muse", "q", "key", 60),
                ("muse", "changed", "key", 30),
                ("duet", "q", "key", 30),
            ):
                with self.assertRaises(Conflict):
                    self.s.create("dots", *args)

    def test_resolution_and_cancellation(self):
        for i, (actor, action) in enumerate(
            itertools.product(("owner", "dots"), ("resolve", "cancel"))
        ):
            tid = self.s.create("dots", "pickle", "가는 표", str(i))["id"]
            self.s.act("pickle", tid, 1, "accept")
            final = self.s.act(actor, tid, 2, action)
            self.assertEqual(final["state"], "resolved" if action == "resolve" else "cancelled")
            for version in (2, 3):
                with self.assertRaises(Conflict):
                    self.s.act("pickle", tid, version, "reply", "late result")
            self.assertEqual(self.s.tasks("dots")[0], final)
            self.assertEqual(self.s.act("pickle", tid, 3, "ack")["acked"], ["pickle"])
        tid = self.s.create("dots", "pickle", "오는 표", "back")["id"]
        rejected = self.s.act("pickle", tid, 1, "reject", "확인 불가")
        self.assertEqual((rejected["state"], rejected["answer"]), ("rejected", "확인 불가"))

    def race(self, operation):
        # Separate connections exercise SQLite serialization, not just a Python lock.
        peers = [self.s, self.open_store()]
        start = threading.Barrier(2)

        def go(store):
            start.wait(timeout=5)
            try:
                return operation(store)
            except Conflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(go, peers))

    def test_concurrent_create_accept_and_ack(self):
        a, b = self.race(lambda s: s.create("dots", "muse", "q", "key"))
        self.assertEqual(a, b)
        tid = a["id"]
        claimed = self.race(lambda s: s.act("muse", tid, 1, "accept"))
        self.assertEqual(claimed.count(None), 1)
        receipts = self.race(lambda s: s.act("dots", tid, 2, "ack"))
        self.assertEqual(receipts[0]["acked"], ["dots"])
        self.assertEqual(receipts[0], receipts[1])
        self.assertEqual([e["action"] for e in self.s.events()], ["ack", "accept", "create"])

    def test_shared_memory(self):
        m = self.s.remember("dots", "신발", "270", ["muse", "muse"])
        self.assertEqual(m["audience"], ["muse"])
        self.assertEqual(self.s.memories("muse"), [m])
        self.assertEqual(self.s.memories("dots"), [m])
        self.assertEqual(self.s.memories("duet"), [])
        with self.assertRaises(Forbidden):
            self.s.remember("muse", "신발", "280", ["pickle"], m["version"])
        with self.assertRaises(Invalid):
            self.s.remember("dots", "신발", "280", ["unknown"], m["version"])
        updated = self.s.remember("owner", "신발", "275", ["duet"], m["version"])
        self.assertEqual(updated["author"], "dots")
        self.assertEqual(self.s.memories("muse"), [])
        self.assertEqual(self.s.memories("duet"), [updated])
        self.s.remember("dots", "신발", "", [], updated["version"])
        self.assertEqual(self.s.memories(), [])
        restored = self.s.remember("dots", "신발", "280", ["duet"])
        with self.assertRaises(Conflict):
            self.s.remember("dots", "신발", "275", ["duet"], m["version"])
        self.assertEqual(self.open_store().memories(), [restored])

    def test_clear_preserves_stale_reference_safety(self):
        old = self.s.create("duet", "muse", "q", "key")
        self.s.remember("owner", "size", "270", ["duet"])
        self.s.clear()
        self.assertEqual((self.s.tasks(), self.s.events(), self.s.memories()), ([], [], []))
        new = self.s.create("duet", "muse", "q", "key")
        self.assertGreater(new["id"], old["id"])
        with self.assertRaises(Forbidden):
            self.s.act("muse", old["id"], 1, "accept")


if __name__ == "__main__":
    unittest.main()
