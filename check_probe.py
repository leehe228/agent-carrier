"""Exercise the one-agent UI against an isolated external or local HTTP client."""

import argparse
import re
import tempfile
import time
from urllib.parse import urlsplit

from app import build
from check_bridge import Client


def run(transport):
    with tempfile.TemporaryDirectory() as directory:
        app = build(directory, 18746, 0)
        app.testing = True
        probe = app.extensions["probe"]
        owner = app.test_client()
        base = "http://127.0.0.1:18746"

        def get(path):
            return owner.get(path, base_url=base)

        csrf = re.search('name="csrf" value="([^"]+)"', get("/").text)[1]

        def post(**form):
            res = owner.post("/probe", base_url=base, data=dict(form, csrf=csrf))
            assert res.status_code == 303

        def status():
            return get("/probe/status").json

        try:
            post(agent="dots", transport=transport, action="start")
            for _ in range(110):
                if status()["phase"] != "starting":
                    break
                time.sleep(1)
            info = status()
            if info["phase"] != "waiting":
                raise RuntimeError(info["label"])
            assert "message" not in info
            ticket = urlsplit(
                re.search(r"https?://[^/\s]+/join/[A-Za-z0-9_-]+", get("/probe").text)[0]
            )
            client = Client(f"{ticket.scheme}://{ticket.netloc}")
            assert (ticket.scheme == "https") == (transport == "https")
            for route in ("/", "/probe/status", "/probe", "/trial/status"):
                client.request(route, status=404)
            client.request(ticket.path)
            assert status()["phase"] == "waiting"
            client.request(ticket.path, {})
            assert client.inbox()["agent"] == "dots"
            print("PASS", transport, "pair, hidden management, repeat inbox")
            client.request(
                "/submit", dict(action="create", recipient="pickle", question="unrelated"), 400
            )
            client.request("/submit", dict(action="remember", name="invalid", value="invalid"), 400)
            client.send("muse", 275)
            client.send("muse", 275)
            tasks = client.inbox()["tasks"]
            assert len(tasks) == 1
            item = tasks[0]
            word = re.search("확인 단어 ([A-F0-9]{6})", item["answer"])[1]
            assert status()["phase"] == "replied"
            assert word not in get("/probe").text and word not in get("/probe/status").text
            client.act(item, "ack")
            assert status()["phase"] == "ack"
            post(action="compare", run=info["run"], word="000000" if word != "000000" else "FFFFFF")
            assert status()["phase"] == "ack"
            post(action="compare", run=info["run"], word=word)
            assert status()["phase"] == "matched"
            assert not app.extensions["store"].tasks()
            assert not app.extensions["links"].listing()
            assert probe.active is None
            print(
                "PASS isolated echo, duplicate submit, ack, incorrect & correct comparison, shutdown"
            )
        finally:
            probe.finish()
            app.extensions["store"].close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--https", action="store_true")
    run("https" if p.parse_args().https else "local")
