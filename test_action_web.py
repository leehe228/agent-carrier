"""HTTP checks for the pre-action gate using in-process Flask clients only."""

import re
import tempfile
import unittest

from app import build


LOCAL = "http://127.0.0.1:18746"
KEY = "mail.reply:ref-482"


class ActionWebTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = build(tmp.name, 18746, 0)
        self.app.testing = True
        self.addCleanup(self.app.extensions["store"].close)
        self.pickle = self.join("pickle")
        self.dots = self.join("dots")

    def token(self, client, path):
        page = client.get(path, base_url=LOCAL)
        self.assertEqual(page.status_code, 200)
        return re.search('name="csrf" value="([^"]+)"', page.text).group(1)

    def snapshot(self, client, *receipts):
        response = client.get("/api/v1/inbox", base_url=LOCAL)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('"receipt"', response.text)
        for receipt in receipts:
            self.assertNotIn(receipt, response.text)
        return response.json

    def join(self, actor):
        client = self.app.test_client()
        path = "/join/" + self.app.extensions["links"].issue(actor, LOCAL)
        result = client.post(path, base_url=LOCAL, data={"csrf": self.token(client, path)})
        self.assertEqual(result.status_code, 303)
        inbox = self.snapshot(client)
        self.assertEqual(inbox["agent"], actor)
        return client, inbox["csrf"]

    def submit(self, login, action, item=None, *, status=200, owner=False, origin=LOCAL, **extra):
        client, token = login
        fields = dict(action=action, csrf=token, claim_key=KEY)
        if item:
            fields.update(version=item["version"], claim_key=item["key"])
            if "receipt" in item:
                fields["receipt"] = item["receipt"]
        fields.update(extra)
        result = client.post(
            "/owner/submit" if owner else "/submit",
            base_url=LOCAL,
            data=fields,
            headers={"Accept": "application/json", "Origin": origin},
        )
        self.assertEqual(result.status_code, status)
        if status == 200:
            self.assertTrue(result.is_json)
            self.assertIn("no-store", result.headers["Cache-Control"])
            return result.json

    def test_only_fresh_attempt_gets_receipt_and_done_requires_check(self):
        first = self.submit(self.pickle, "claim", claim_key=f" {KEY.upper()} ")
        self.assertIs(first["acquired"], True)
        self.assertEqual((first["key"], first["holder"], first["state"]), (KEY, "pickle", "working"))
        self.assertTrue(first["receipt"])
        public = {k: v for k, v in first.items() if k not in ("acquired", "receipt")}
        for login in (self.pickle, self.dots):
            replay = self.submit(login, "claim")
            self.assertEqual(replay, dict(public, acquired=False))
            self.submit(login, "claim_check", replay, status=403)

        self.submit(self.pickle, "claim_done", first, status=409, checked="true")
        checked = self.submit(self.pickle, "claim_check", first)
        self.assertIs(checked["checked"], True)
        self.assertNotEqual(first["receipt"], checked["receipt"])
        self.assertEqual(first["version"], checked["version"])
        self.submit(self.pickle, "claim_check", first, status=409)
        self.submit(self.pickle, "claim_check", checked, status=409)
        for stale_action in ("claim_release", "claim_uncertain", "claim_done"):
            self.submit(self.pickle, stale_action, first, status=409)
        for client, _ in (self.pickle, self.dots):
            inbox = self.snapshot(client, first["receipt"], checked["receipt"])
            self.assertEqual(inbox["claims"], [public])
        done = self.submit(self.pickle, "claim_done", checked)
        self.assertEqual(done["state"], "done")
        self.assertNotIn("receipt", done)
        self.submit(self.pickle, "claim_done", checked, status=409)
        self.assertEqual(self.submit(self.dots, "claim"), dict(done, acquired=False))

    def test_holder_can_release_or_report_uncertainty_before_check(self):
        for action, state in (("claim_release", "released"), ("claim_uncertain", "uncertain")):
            with self.subTest(action=action):
                item = self.submit(self.pickle, "claim", claim_key=f"sample:{state}")
                self.submit(self.dots, action, item, status=403)
                result = self.submit(self.pickle, action, item)
                self.assertEqual(result["state"], state)
                self.assertNotIn("receipt", result)
                self.submit(self.pickle, "claim_check", item, status=409)
                replay = self.submit(self.dots, "claim", claim_key=item["key"])
                self.assertIs(replay["acquired"], state == "released")

    def test_receipts_bound_to_actor_key_version_and_login(self):
        first = self.submit(self.pickle, "claim")
        for change in (
            {"claim_key": "mail.reply:ref-483"},
            {"version": first["version"] + 1},
            {"receipt": "invalid." + first["receipt"]},
        ):
            self.submit(self.pickle, "claim_check", first, status=403, **change)
        checked = self.submit(self.pickle, "claim_check", first)
        new_login = self.join("pickle")
        self.assertNotEqual(new_login[1], self.pickle[1])
        # A new login has its own valid CSRF token. The old signed receipt must still fail.
        for login in (self.dots, new_login, self.pickle):
            self.submit(login, "claim_check", first, status=403)
            self.submit(login, "claim_done", checked, status=403)
        self.assertFalse(self.submit(new_login, "claim")["acquired"])
        self.assertEqual(self.snapshot(new_login[0])["claims"][0]["state"], "working")

    def test_owner_review_and_stale_receipts_after_release(self):
        client = self.app.test_client()
        owner = client, self.token(client, "/")
        self.submit(owner, "claim", owner=True, status=403)
        first = self.submit(self.pickle, "claim")
        checked = self.submit(self.pickle, "claim_check", first)
        self.submit(owner, "claim_release", first, owner=True, status=400)
        held = self.submit(self.pickle, "claim_uncertain", checked)
        self.assertEqual(held["state"], "uncertain")
        self.assertNotIn("receipt", held)
        self.assertFalse(self.submit(self.dots, "claim")["acquired"])
        self.submit(self.pickle, "claim_release", held, verified="yes", status=403)
        for action in ("claim_done", "claim_release"):
            self.submit(owner, action, held, owner=True, status=400)
            self.submit(owner, action, held, owner=True, status=400, verified="no")
        self.assertEqual(self.snapshot(self.dots[0])["claims"], [held])
        released = self.submit(owner, "claim_release", held, owner=True, verified="yes")
        self.assertEqual(released["state"], "released")
        self.submit(self.pickle, "claim_check", first, status=409)
        self.submit(self.pickle, "claim_done", checked, status=409)

        # Even reacquiring the same key in the same session cannot revive old receipts.
        fresh = self.submit(self.pickle, "claim")
        self.assertTrue(fresh["acquired"])
        self.assertGreater(fresh["version"], released["version"])
        self.submit(self.pickle, "claim_check", first, status=409)
        self.submit(self.pickle, "claim_done", checked, status=409)
        self.assertEqual(self.snapshot(self.dots[0])["claims"][0]["version"], fresh["version"])

    def test_csrf_origin_and_login_before_writes(self):
        anonymous = self.app.test_client()
        self.submit((anonymous, self.token(anonymous, "/")), "claim", status=403)
        for bad in ({"csrf": ""}, {"csrf": self.dots[1]}, {"origin": "https://example.invalid"}):
            self.submit(self.pickle, "claim", status=403, **bad)
        self.assertEqual(self.snapshot(self.pickle[0])["claims"], [])
        first = self.submit(self.pickle, "claim")
        self.submit(self.pickle, "claim_check", first, csrf="", status=403)
        checked = self.submit(self.pickle, "claim_check", first)
        self.submit(self.pickle, "claim_done", checked, csrf=self.dots[1], status=403)
        self.assertEqual(self.snapshot(self.pickle[0])["claims"][0]["state"], "working")


if __name__ == "__main__":
    unittest.main()
