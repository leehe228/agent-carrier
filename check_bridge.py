"""Opt-in HTTPS smoke. Isolated data and four synthetic clients, no provider accounts."""

import http.cookiejar
import json
import re
import secrets
import tempfile
import threading
import time
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPCookieProcessor, Request
from app import build, guests, create_server


class Client:
    def __init__(self, base):
        self.browser = build_opener(HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.base = base
        self.token = ""

    def request(self, path, form=None, status=200):
        opts = {}
        if form is not None:
            opts = dict(
                data=urlencode(dict(form, csrf=self.token)).encode(),
                headers={"Origin": self.base, "Accept": "application/json"},
            )
        try:
            response = self.browser.open(Request(self.base + path, **opts), timeout=10)
        except HTTPError as e:
            response = e
        with response:
            if response.status != status:
                raise RuntimeError(f"{path.split('/')[1]} expected {status}, got {response.status}")
            data = response.read().decode()
            if response.headers.get_content_type() == "application/json":
                obj = json.loads(data)
                self.token = obj.get("csrf", self.token)
                return obj
            m = re.search('name="csrf" value="([^"]+)"', data)
            if m:
                self.token = m[1]
            return data

    def inbox(self):
        return self.request("/api/v1/inbox")

    def submit(self, **fields):
        return self.request("/submit", fields)

    def send(self, to, size):
        return self.submit(
            action="create",
            recipient=to,
            key=secrets.token_hex(16),
            question=f"[테스트] 검정 운동화 {size} 재고 확인",
        )

    def act(self, item, action, answer=""):
        return self.submit(id=item["id"], action=action, version=item["version"], answer=answer)


def exercise(app, base):
    probe = Client(base)
    for path, code in [("/", 404), ("/inbox", 403), ("/api/v1/inbox", 403)]:
        probe.request(path, status=code)
    for path in ("/gateway", "/connect/dots", "/owner/submit"):
        probe.request(path, {}, 404)
    print("PASS HTTPS management endpoints hidden and anonymous inbox refused")
    clients = {}
    for name in ("dots", "muse", "duet", "pickle"):
        path = "/join/" + app.extensions["links"].issue(name, base)
        cli = clients[name] = Client(base)
        cli.request(path)
        cli.request(path, {})
        assert cli.inbox()["agent"] == name
        probe.request(path, status=403)
    print("PASS four independent HTTPS cookie jars, one-use joins and revisits")
    d, m, c, p = clients.values()
    stock = d.send("muse", 275)
    assert m.inbox()["tasks"][0] == stock and not p.inbox()["tasks"]
    started = m.act(stock, "accept")
    reply = m.act(started, "reply", "검정 275 재고 있음")
    assert d.inbox()["tasks"][0]["answer"] == "검정 275 재고 있음"
    assert d.act(reply, "ack")["acked"] == ["dots"]
    print("PASS synthetic Dots -> Muse -> Dots")
    job = c.send("pickle", 270)
    assert p.inbox()["tasks"][0] == job
    end = c.act(job, "resolve")
    p.request("/submit", dict(action="accept", id=job["id"], version=1), 409)
    assert p.inbox()["tasks"][0]["state"] == "resolved"
    assert p.act(end, "ack")["acked"] == ["pickle"]
    print("PASS synthetic Duet -> Pickle stop and stale form")
    note = p.submit(action="remember", name="테스트 치수", value="270", audience="duet", version=0)
    assert c.inbox()["memories"] == [note] and not m.inbox()["memories"]
    app.extensions["links"].revoke("duet")
    c.request("/inbox", status=403)
    print("PASS memory scope and immediate session revocation")


def run():
    with tempfile.TemporaryDirectory() as directory:
        app = build(directory, 8765, 0)
        server = create_server(guests(app), host="127.0.0.1", port=0, max_request_body_size=32768)
        worker = threading.Thread(target=server.run, daemon=True)
        worker.start()
        bridge = app.extensions["tunnel"]
        bridge.port = int(server.effective_port)
        try:
            bridge.start(minutes=4)
            for _ in range(100):
                info = bridge.status()
                if info["error"]:
                    raise RuntimeError(info["error"])
                if info["url"]:
                    try:
                        if Client(info["url"]).request("/health")["agent_only"]:
                            break
                    except (TimeoutError, URLError, RuntimeError) as exc:
                        print("Waiting for HTTPS route:", type(exc).__name__, str(exc)[:100])
                time.sleep(1)
            else:
                raise RuntimeError("Tunnel readiness failed")
            exercise(app, info["url"])
        finally:
            bridge.stop()
            server.task_dispatcher.shutdown()
            server.trigger.pull_trigger(lambda: server.asyncore.close_all(server._map))
            worker.join(4)
            assert not worker.is_alive()
            app.extensions["store"].close()
            print("Temporary HTTPS route closed")


if __name__ == "__main__":
    run()
