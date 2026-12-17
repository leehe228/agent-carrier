import unittest
import re
import time
from urllib.parse import urlsplit
from app import build, guests
from probe import Probe
from check_bridge import Client


def check(probe, mode):
    probe.start("dots", mode)
    try:
        for _ in range(100):
            status = probe.status(True)
            if status["phase"] != "starting":
                break
            time.sleep(1)
        assert status["phase"] == "waiting", status["label"]
        url = urlsplit(status["message"].splitlines()[-1])
        origin = f"{url.scheme}://{url.netloc}"
        agent = Client(origin)
        for path in ["/", "/inbox", "/api/v1/inbox", "/submit", "/probe/status"]:
            agent.request(path, status=404)
        page = agent.request(url.path)
        assert "테스트 요청 보내기" in page and "확인 단어" not in page
        assert probe.status()["phase"] == "waiting"
        Client(origin).request(url.path, {"action": "create"}, 403)
        result = agent.request(url.path, {"action": "create"})
        assert "작업 #1" in result
        assert agent.request(url.path, {"action": "create"}) == result
        assert probe.status()["phase"] == "replied"
        word = re.search("확인 단어 ([A-F0-9]{6})", result)[1]
        other = Client(origin)
        assert other.request(url.path) == result
        assert "확인이 기록" in other.request(url.path, {"action": "ack"})
        assert probe.status()["phase"] == "ack"
        assert not probe.finish(status["run"], "bad")
        assert probe.finish(status["run"], word)
        assert probe.status()["phase"] == "matched"
        assert not probe.active
    finally:
        probe.finish()


class QuickTest(unittest.TestCase):
    def test_quick(self):
        check(Probe(build, guests), "quick-local")
