"""Explicit opt-in test of both listeners, using disposable data and HTTPS clients."""

import html
import json
import re
import socket
import subprocess
import sys
import tempfile
import time
from http.cookiejar import CookieJar
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPCookieProcessor, Request

from check_bridge import Client


def run():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    browser = build_opener(HTTPCookieProcessor(CookieJar()))

    def page(path="/", form=None):
        req = Request(
            origin + path,
            headers={"Origin": origin},
            data=urlencode(form).encode() if form else None,
        )
        with browser.open(req, timeout=10) as res:
            return res.read().decode()

    with tempfile.TemporaryDirectory() as directory:
        process = subprocess.Popen(
            [sys.executable, "app.py", "--port", str(port), "--data", directory]
        )
        try:
            time.sleep(1)
            csrf = re.search('name="csrf" value="([^"]+)"', page())[1]
            page("/gateway", dict(mode="start", csrf=csrf))
            for _ in range(60):
                text = page()
                if "외부 연결 중" in text:
                    break
                if 'id="waiting"' not in text:
                    raise RuntimeError("HTTPS confirmation failed")
                time.sleep(2)
            else:
                raise TimeoutError("HTTPS confirmation timed out")
            print("PASS UI enabled external listener")
            plan = page("/trial", dict(sender="dots", recipient="muse", size="275", csrf=csrf))
            paths = re.findall(r"https://([a-z0-9-]+\.trycloudflare\.com)(/join/[-\w]+)", plan)
            assert len(paths) == 2
            url = html.unescape(re.search('data-url="([^"]+)"', plan)[1])

            def stage():
                return json.loads(page(url))["stage"]

            assert stage() == 0
            clients = []
            for host, path in paths:
                c = Client("https://" + host)
                c.request("/", status=404)
                c.request("/trial/status", status=404)
                c.request(path)
                c.request(path, {})
                c.inbox()
                clients.append(c)
            a, b = clients
            job = a.send("muse", 275)
            assert stage() == 1
            accepted = b.act(job, "accept")
            result = b.act(accepted, "reply", "검정 275 재고 있음")
            assert stage() == 2
            a.act(result, "ack")
            assert stage() == 3
            print("PASS HTTP loopback owner + synthetic HTTPS clients, stages 0,1,2,3")
            assert "로컬 테스트" in page("/gateway", dict(mode="stop", csrf=csrf))
            print("PASS owner shutdown")
        finally:
            process.terminate()
            process.wait(timeout=10)


if __name__ == "__main__":
    run()
