"""HTTP tests for owner/agent isolation, trigger progress and recovery."""

import re
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from app import build, due
from bridge import SESSION_SECONDS, LINK_SECONDS
from store import AGENTS, Forbidden
from trial import QUESTIONS

LOCAL = "http://127.0.0.1:18746"
GUEST = "https://example.trycloudflare.com"


class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = build(self.tmp.name, 18746, 0)
        self.app.testing = True
        self.db = self.app.extensions["store"]
        self.addCleanup(self.db.close)
        self.links = self.app.extensions["links"]
        self.owner = self.app.test_client()

    @staticmethod
    def token(response):
        return re.search('name="csrf" value="([^"]+)"', response.text).group(1)

    def post(self, client, path, data, status=200, origin=LOCAL, extra=None):
        result = client.post(
            path,
            data=data,
            base_url=origin,
            headers={"Origin": origin, "Accept": "application/json"},
            environ_overrides=extra or {},
        )
        self.assertEqual(result.status_code, status)
        return result

    def join(self, path):
        user = self.app.test_client()
        preview = user.get(path, base_url=LOCAL)
        self.assertEqual(preview.status_code, 200)
        # A preview does not consume the link.
        page = user.get(path, base_url=LOCAL)
        self.post(user, path, {"csrf": self.token(page)}, 303)
        self.assertEqual(self.owner.get(path, base_url=LOCAL).status_code, 403)
        inbox = user.get("/api/v1/inbox", base_url=LOCAL).json
        return user, inbox["csrf"], inbox["agent"]

    def test_probe_actions_match_selected_transport(self):
        probe = self.app.extensions["probe"]

        def page(transport, **fields):
            info = dict(phase="waiting", label="준비", run="test", events={},
                        agent="dots", target="muse", transport=transport, **fields)
            with patch.object(probe, "status", return_value=info):
                return self.owner.get("/probe", base_url=LOCAL).text

        local, public = LOCAL + "/test/a", GUEST + "/test/a"
        for body in [page("local", message="시험\n" + local),
                     page("pair-local", messages=[local, local + "b", local])]:
            self.assertIn('href="' + local + '"', body)
            self.assertNotIn("data-copy", body)
            self.assertNotIn("<textarea", body)
            self.assertIn("비서 앱에 보내지 마세요", body)
        for transport in ["quick", "https"]:
            body = page(transport, message="시험\n" + public)
            self.assertIn(public, body)
            self.assertIn('data-copy="probe-prompt"', body)
        body = page("pair", messages=[public, public + "b", public])
        self.assertEqual(body.count('data-copy="pair-msg-'), 3)

    def test_guided_round_trip_and_elapsed_steps(self):
        token = self.token(self.owner.get("/", base_url=LOCAL))
        for i, sender in enumerate(AGENTS):
            dest = AGENTS[(i + 1) % 4]
            for k in AGENTS:
                self.links.revoke(k)
            size = "275" if i % 2 == 0 else "270"
            form = dict(sender=sender, recipient=dest, size=size)
            page = self.post(self.owner, "/trial", dict(form, csrf=token))
            paths = re.findall(r"http://127.0.0.1:18746(/join/[A-Za-z0-9_-]+)", page.text)
            self.assertEqual(len(paths), 2)
            self.assertNotIn("[질문 전문]", page.text)
            first = page.text.split('id="msg-1">')[1].split("</textarea>")[0]
            self.assertIn(QUESTIONS[size], first)
            self.assertNotIn("품절", first)
            self.assertNotIn("연결만 하고", first)
            a, ca, ka = self.join(paths[0])
            b, cb, kb = self.join(paths[1])
            self.assertEqual((ka, kb), (sender, dest))
            newest = (self.db.tasks() or [{"id": 0}])[0]["id"]
            uri = "/trial/status?" + urlencode(dict(form, after=newest))

            def stage():
                return self.owner.get(uri, base_url=LOCAL).json["stage"]

            self.assertEqual(stage(), 0)
            # Owner simulations can't prove agent-originated traffic.
            sample = self.db.create(sender, dest, QUESTIONS[size], "fake", seeded=True)
            self.assertEqual(stage(), 0)
            self.db.act("owner", sample["id"], 1, "cancel")
            t = self.post(
                a,
                "/submit",
                dict(
                    csrf=ca,
                    sender=dest,
                    recipient=dest,
                    question=QUESTIONS[size],
                    key="round",
                    action="create",
                ),
            ).json
            self.assertEqual(due(t), (dest, "receive"))
            self.assertEqual(stage(), 1)
            self.post(b, "/submit", dict(csrf=cb, version=1, id=t["id"], action="accept"))
            r = self.post(
                b, "/submit", dict(csrf=cb, version=2, id=t["id"], action="reply", answer="품절")
            ).json
            self.assertEqual(due(r), (sender, "collect"))
            self.assertEqual(stage(), 2)
            self.assertEqual(a.get("/inbox", base_url=LOCAL).status_code, 200)
            self.assertEqual(stage(), 2)
            ack = self.post(a, "/submit", dict(csrf=ca, version=3, id=t["id"], action="ack")).json
            self.assertEqual(due(ack), (None, None))
            self.assertEqual(stage(), 3)
            self.assertNotIn("/join/", self.post(self.owner, "/trial", dict(form, csrf=token)).text)

    def test_untrusted_content_and_stale_memory(self):
        a, csrf, _ = self.join("/join/" + self.links.issue("pickle", LOCAL))
        val = "<script>setState()</script>"
        form = dict(
            action="remember", name="테스트 치수", value=val, audience="dots", version=0, csrf=csrf
        )
        memory = self.post(a, "/submit", form).json
        self.post(a, "/submit", form, 409)
        self.assertNotIn(val, a.get("/inbox", base_url=LOCAL).text)
        self.post(a, "/submit", dict(form, version=memory["version"], value=""))
        self.assertFalse(self.db.memories("dots"))

    def test_turn_off_reissue_and_expire(self):
        with patch("bridge.time.time", return_value=1000):
            a = self.links.issue("duet", LOCAL)
            b = self.links.issue("duet", LOCAL)
            with self.assertRaises(Forbidden):
                self.links.exchange(a, LOCAL, True)
            _, sid = self.links.exchange(b, LOCAL, True)
            c = self.links.issue("duet", LOCAL)
            self.assertEqual(self.links.verify(sid, LOCAL), "duet")
            with self.assertRaises(Forbidden):
                self.links.verify(sid, GUEST)
        with patch("bridge.time.time", return_value=1000 + LINK_SECONDS):
            with self.assertRaises(Forbidden):
                self.links.exchange(c, LOCAL, True)
        with patch("bridge.time.time", return_value=1000 + SESSION_SECONDS):
            with self.assertRaises(Forbidden):
                self.links.verify(sid, LOCAL)
        self.assertFalse(self.links.listing())

    def test_guest_listener_and_forms(self):
        tunnel = self.app.extensions["tunnel"]
        with patch.object(tunnel, "status", return_value={"url": GUEST}):
            external = {"carrier.guest": True}

            def get(path, base=GUEST):
                return self.owner.get(path, base_url=base, environ_overrides=external)

            for path in ("/", "/trial/status", "/nonexistent"):
                self.assertEqual(get(path).status_code, 404)
            for path in ("/gateway", "/connect/dots", "/owner/submit", "/trial"):
                self.post(self.owner, path, {}, 404, GUEST, external)
            self.assertEqual(get("/health", LOCAL).status_code, 404)
            self.assertEqual(get("/inbox").status_code, 403)
            path = "/join/" + self.links.issue("dots", GUEST)
            token = self.token(get(path))
            self.post(self.owner, path, {}, 403, GUEST, external)
            ok = self.post(self.owner, path, {"csrf": token}, 303, GUEST, external)
            for cookie in ok.headers.getlist("Set-Cookie"):
                self.assertIn("Secure", cookie)
                self.assertIn("HttpOnly", cookie)
            self.assertEqual(get("/api/v1/inbox").json["agent"], "dots")
        self.assertEqual(get("/api/v1/inbox").status_code, 404)

    def test_owner_rejects_cross_origin(self):
        token = self.token(self.owner.get("/", base_url=LOCAL))
        self.assertEqual(
            self.owner.post(
                "/connect/pickle",
                base_url=LOCAL,
                data={"csrf": token},
                headers={"Origin": "https://example.org"},
            ).status_code,
            403,
        )
        self.assertEqual(self.owner.get("/", base_url=GUEST).status_code, 403)
        self.assertEqual(self.owner.get("/", base_url="http://spoof.invalid").status_code, 403)
        self.assertFalse(self.links.pending())


if __name__ == "__main__":
    unittest.main()
