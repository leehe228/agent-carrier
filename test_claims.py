"""Exercise the pre-execution gate with independent SQLite connections."""

import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from store import AGENTS, Conflict, Forbidden, Invalid, Store


class ClaimTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "carrier.sqlite")
        self.store = self.connection()

    def connection(self):
        store = Store(self.path)
        self.addCleanup(store.close)
        return store

    def test_two_connections_one_winner(self):
        other = self.connection()
        for rival in ("muse", "dots"):
            with self.subTest(rival=rival):
                gate = threading.Barrier(2)
                key = f"rail:{rival}"

                def attempt(store, actor, raw_key):
                    gate.wait(timeout=5)
                    return store.claim(actor, raw_key)

                with ThreadPoolExecutor(max_workers=2) as pool:
                    left = pool.submit(attempt, self.store, "dots", key)
                    right = pool.submit(attempt, other, rival, f"  {key.upper()}  ")
                    a, b = left.result(), right.result()
                left_won = a.pop("acquired")
                self.assertIs(b.pop("acquired"), not left_won)
                self.assertEqual(a, b)
                self.assertEqual(a, self.store.claim_status("duet", key))
                self.assertEqual(a["key"], key)
                self.assertEqual(a["state"], "working")
                self.assertEqual(a["holder"], "dots" if left_won else rival)

    def test_no_automatic_release_or_renewal(self):
        with patch("store.time.time", return_value=10):
            initial = self.store.claim("dots", "Shoe_1.2:Test-3")
        self.assertIs(initial.pop("acquired"), True)
        key = "shoe_1.2:test-3"
        self.assertEqual(initial["key"], key)
        with patch("store.time.time", return_value=10**9):
            reopened = self.connection()
            for actor in AGENTS:
                self.assertEqual(reopened.claim(actor, key), dict(initial, acquired=False))
            self.assertEqual(reopened.claims("owner"), [initial])

    def test_release_and_reclaim_fences_old_writes(self):
        key = "job-001"
        self.assertIsNone(self.store.claim_status("owner", key))
        first = self.store.claim("muse", key)
        released = self.store.finish_claim("muse", key.upper(), first["version"], "release")
        self.assertEqual(released["state"], "released")
        with self.assertRaises(Conflict):
            self.store.finish_claim("owner", key, released["version"], "done")
        next_claim = self.store.claim("muse", key)
        self.assertIs(next_claim["acquired"], True)
        self.assertGreater(next_claim["version"], released["version"])
        with self.assertRaises(Conflict):
            self.store.finish_claim("muse", key, first["version"], "done")
        self.store.finish_claim("owner", key, next_claim["version"], "release")
        new = self.store.claim("pickle", key)
        self.assertIs(new["acquired"], True)
        self.assertEqual(new["holder"], "pickle")
        done = self.store.finish_claim("pickle", key, new["version"], "done")
        self.assertEqual(done["state"], "done")
        self.assertEqual(self.store.claim("duet", key), dict(done, acquired=False))
        self.assertEqual(self.store.claims("dots"), [done])
        with self.assertRaises(Conflict):
            self.store.finish_claim("owner", key, done["version"], "release")

    def test_uncertain_requires_owner_review(self):
        for action, target in (("done", "done"), ("release", "released")):
            key = f"verify:{action}"
            first = self.store.claim("duet", key)
            held = self.store.finish_claim("duet", key, first["version"], "uncertain")
            self.assertEqual(held["state"], "uncertain")
            for actor in AGENTS:
                self.assertEqual(self.store.claim(actor, key), dict(held, acquired=False))
                with self.assertRaises(Forbidden):
                    self.store.finish_claim(actor, key, held["version"], action)
            with self.assertRaises(Conflict):
                self.store.finish_claim("owner", key, held["version"], "uncertain")
            result = self.store.finish_claim("owner", key, held["version"], action)
            self.assertEqual((result["state"], result["holder"]), (target, "duet"))
            self.assertIs(self.store.claim("pickle", key)["acquired"], action == "release")

    def test_validation_and_authorization(self):
        bad_keys = (None, [], 3, "ab", "x" * 97, ".bad", "a b", "a@b", "k/u", "abc\0", "한글키")
        for key in bad_keys:
            with self.subTest(key=key), self.assertRaises(Invalid):
                self.store.claim("dots", key)
        for actor in ("owner", "visitor"):
            with self.assertRaises(Forbidden):
                self.store.claim(actor, "abc")
        with self.assertRaises(Forbidden):
            self.store.claims("visitor")
        with self.assertRaises(Forbidden):
            self.store.claim_status("visitor", "abc")
        with self.assertRaises(Conflict):
            self.store.finish_claim("owner", "abc", 1, "done")
        key = "0" * 96
        original = self.store.claim("dots", key)
        self.assertIs(original.pop("acquired"), True)
        version = original["version"]
        for action in ("done", "release", "uncertain"):
            with self.assertRaises(Forbidden):
                self.store.finish_claim("pickle", key, version, action)
        for invalid in (0, None, True, "1", 1.5, 2**63):
            with self.assertRaises(Invalid):
                self.store.finish_claim("dots", key, invalid, "done")
        for invalid in (None, [], "released", "working"):
            with self.assertRaises(Invalid):
                self.store.finish_claim("dots", key, version, invalid)
        self.assertEqual(self.store.claims("owner"), [original])
        done = self.store.finish_claim("owner", key, version, "done")
        self.assertEqual(done["state"], "done")

    def test_workspace_scope_recency_and_reset(self):
        with patch("store.time.time", return_value=100):
            first = self.store.claim("muse", "abc")
            self.store.claim("duet", "xyz")
            self.assertEqual([c["key"] for c in self.store.claims("owner")], ["xyz", "abc"])
        with patch("store.time.time", return_value=101):
            self.store.finish_claim("owner", "abc", first["version"], "uncertain")
        for actor in (*AGENTS, "owner"):
            rows = self.store.claims(actor)
            self.assertEqual([c["key"] for c in rows], ["abc", "xyz"])
            self.assertEqual(set(rows[0]), {"key", "holder", "state", "version", "updated"})
        self.store.clear()
        self.assertEqual(self.store.claims("owner"), [])
        self.store.claim("muse", "abc")
        with self.assertRaises(Conflict):
            self.store.finish_claim("muse", "abc", first["version"], "done")


if __name__ == "__main__":
    unittest.main()
