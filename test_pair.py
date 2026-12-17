"""Exercise two isolated local web roles with cookie-free test links."""

import re
import time
import unittest
from urllib.request import BaseHandler
from urllib.parse import urlsplit

from app import build, guests
from check_bridge import Client
from probe import Probe


class NoCookies(BaseHandler):
    """Observe every response, including redirects and rejected forms."""

    def http_response(self, request, response):
        if response.headers.get_all("Set-Cookie") or request.has_header("Cookie"):
            response.close()
            raise AssertionError("The paired fixture must not send or set cookies")
        return response


def browser(origin):
    client = Client(origin)
    client.browser.add_handler(NoCookies())
    return client


class PairedProbeTests(unittest.TestCase):
    def setUp(self):
        self.probe = Probe(build, guests)
        self.addCleanup(self.probe.finish)
        self.probe.start("dots", "pair-local", target="muse")
        deadline = time.monotonic() + 5
        while self.probe.status()["phase"] == "starting" and time.monotonic() < deadline:
            time.sleep(0.02)
        status = self.probe.status(True)
        self.assertEqual(status["phase"], "waiting", status["label"])
        self.run_id = status["run"]
        self.assertNotIn("messages", self.probe.status())
        self.messages = status["messages"]
        self.assertEqual(len(self.messages), 3)
        links = []
        for message in self.messages:
            urls = re.findall(r"http://127\.0\.0\.1:\d+/test/[\w-]+", message)
            self.assertEqual(len(urls), 1)
            links.append(urlsplit(urls[0]))
        first, second, third = links
        self.assertTrue(first == third and first.netloc == second.netloc)
        self.assertTrue(first.path != second.path)
        self.origin = f"http://{first.netloc}"
        self.send_path, self.reply_path = first.path, second.path
        self.sender, self.recipient = browser(self.origin), browser(self.origin)

    def create(self):
        before = self.sender.request(self.send_path)
        self.assertTrue("확인 단어" not in before and self.reply_path not in before)
        self.assertEqual(self.probe.status()["phase"], "waiting")
        self.sender.request(self.send_path, {"action": "create"})
        self.assertEqual(self.probe.status()["phase"], "sent")
        self.assertTrue(self.probe.status(True)["messages"] == self.messages)
        receive = self.recipient.request(self.reply_path)
        self.assertTrue(self.send_path not in receive and 'name="answer"' in receive)

    def round_trip(self, answer):
        self.create()
        done = self.recipient.request(self.reply_path, {"action": "reply", "answer": answer})
        self.assertTrue("확인 단어" not in done)
        self.assertEqual(self.probe.status()["phase"], "replied")
        self.assertEqual(self.probe.status()["answer_correct"], answer=="재고 있음")
        self.assertTrue(self.probe.status(True)["messages"] == self.messages)
        # A fresh browser can retrieve the result with the sender's original link.
        returning = browser(self.origin)
        result = returning.request(self.send_path)
        self.assertTrue(answer in result)
        word = re.search(r"확인 단어\s+([A-F0-9]{6})\b", result)
        self.assertIsNotNone(word)
        returning.request(self.send_path, {"action": "ack"})
        self.assertEqual(self.probe.status()["phase"], "ack")
        wrong = "000000" if word[1] != "000000" else "111111"
        self.assertFalse(self.probe.finish(self.run_id, wrong))
        self.assertEqual(self.probe.status()["phase"], "ack")
        self.assertTrue(self.probe.finish(self.run_id, word[1]))
        self.assertEqual(self.probe.status()["phase"], "matched")
        self.assertNotIn("messages", self.probe.status(True))
        self.assertFalse(self.probe.active)

    def test_available(self):
        self.round_trip("재고 있음")

    def test_sold_out(self):
        self.round_trip("품절")

    def test_resolution_receipt(self):
        self.create()
        self.sender.request(self.send_path, {"action": "resolve"})
        self.assertEqual(self.probe.status()["phase"], "resolved")
        self.recipient.request(self.reply_path, {"action": "reply", "answer": "재고 있음"}, 400)
        closed = self.recipient.request(self.reply_path)
        self.assertTrue("해결" in closed)
        self.assertNotIn('value="reply"', closed)
        self.recipient.request(self.reply_path, {"action": "ack"})
        self.assertEqual(self.probe.status()["phase"], "resolved_ack")

    def test_role_scope(self):
        for path in ("/", "/probe/status", "/inbox", "/api/v1/inbox"):
            self.sender.request(path, status=404)
        self.create()
        pending = self.probe.status()["phase"]
        self.sender.request(self.send_path, {"action": "reply", "answer": "품절"}, 400)
        self.recipient.request(self.reply_path, {"action": "resolve"}, 400)
        self.recipient.request(self.reply_path, {"action": "reply", "answer": "미정"}, 400)
        self.sender.request(self.reply_path, {"action": "reply", "answer": "품절"}, 403)
        self.recipient.request(self.send_path, {"action": "resolve"}, 403)
        self.assertEqual(self.probe.status()["phase"], pending)
        self.recipient.request(self.reply_path, {"action": "reply", "answer": "재고 있음"})
        self.assertEqual(self.probe.status()["phase"], "replied")
        self.recipient.request(self.reply_path, {"action": "ack"}, 400)
        self.assertEqual(self.probe.status()["phase"], "replied")


if __name__ == "__main__":
    unittest.main()
