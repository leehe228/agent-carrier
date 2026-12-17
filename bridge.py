"""Expiring pair grants and a time-bounded HTTPS tunnel to the agent-only listener."""

import hashlib
import json
from urllib.request import urlopen
import re
import secrets
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

from store import Forbidden, Invalid, AGENTS

LINK_SECONDS = 900
SESSION_SECONDS = 86400


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


class Links:
    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(path)) as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS grants(
                  agent TEXT PRIMARY KEY, ticket TEXT, deadline INTEGER, sid TEXT,
                  expires INTEGER, linked INTEGER, seen INTEGER, origin TEXT, pending_origin TEXT);
            """
            )

    def issue(self, agent, origin):
        if agent not in AGENTS:
            raise Invalid("등록할 비서를 선택하세요.")
        token = secrets.token_urlsafe(32)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                """INSERT INTO grants(agent,ticket,deadline,pending_origin) VALUES(?,?,?,?)
                ON CONFLICT(agent) DO UPDATE SET ticket=excluded.ticket,deadline=excluded.deadline,
                pending_origin=excluded.pending_origin""",
                (agent, digest(token), int(time.time()) + LINK_SECONDS, origin),
            )
        return token

    def exchange(self, token, origin, redeem=False):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            row = db.execute(
                "SELECT agent FROM grants WHERE ticket=? AND deadline>? AND pending_origin=?",
                (digest(token), now, origin),
            ).fetchone()
            if not row:
                raise Forbidden(
                    "연결 주소가 만료되었거나 이미 사용됐습니다. 새 연결 문구를 받아 주세요."
                )
            sid = None
            if redeem:
                sid = secrets.token_urlsafe(32)
                db.execute(
                    """UPDATE grants SET ticket=NULL, deadline=NULL, sid=?, expires=?, linked=?,
                              seen=NULL, origin=pending_origin, pending_origin=NULL WHERE agent=?""",
                    (digest(sid), now + SESSION_SECONDS, now, row[0]),
                )
            return row[0], sid

    def verify(self, sid, origin, visit=False):
        with closing(sqlite3.connect(self.path)) as db, db:
            now = int(time.time())
            row = db.execute(
                "SELECT agent FROM grants WHERE sid=? AND expires>? AND origin=?",
                (digest(sid), now, origin),
            ).fetchone()
            if not row:
                raise Forbidden("유효한 연결이 없습니다. 발급받은 연결 문구로 다시 시작해 주세요.")
            if visit:
                db.execute("UPDATE grants SET seen=? WHERE sid=?", (now, digest(sid)))
            return row[0]

    def listing(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return {
                r["agent"]: dict(r)
                for r in db.execute(
                    "SELECT agent,linked,seen,origin,expires FROM grants WHERE expires>?",
                    (int(time.time()),),
                )
            }

    def pending(self):
        with closing(sqlite3.connect(self.path)) as db:
            return {
                row[0]
                for row in db.execute(
                    "SELECT agent FROM grants WHERE deadline>?", (int(time.time()),)
                )
            }

    def revoke(self, agent):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM grants WHERE agent=?", (agent,))


class Tunnel:
    """No owner traffic is served by the listener that cloudflared forwards to."""

    def __init__(self, port, directory):
        self.port = port
        self.directory = Path(directory).absolute()
        self.lock = threading.RLock()
        self.process = None
        self.url = None
        self.candidate = None
        self.until = 0
        self.error = ""

    def status(self):
        with self.lock:
            if self.process and self.process.poll() is not None:
                self.stop()
                self.error = "터널이 종료됐습니다. 네트워크를 확인하세요."
            if self.process and time.time() >= self.until:
                self.stop()
            return dict(
                url=self.url,
                until=self.until,
                error=self.error,
                starting=bool(self.process and not self.url),
            )

    def start(self, minutes=30):
        with self.lock:
            if self.process:
                return
            path = shutil.which("cloudflared")
            if not path or not self.port:
                raise Invalid("cloudflared 실행 파일과 비서 전용 포트가 필요합니다.")
            self.error = ""
            self.process = subprocess.Popen(
                [
                    path,
                    "tunnel",
                    "--no-autoupdate",
                    "--protocol",
                    "http2",
                    "--url",
                    f"http://127.0.0.1:{self.port}",
                ],
                cwd=self.directory,
                env={"HOME": str(self.directory)},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            self.until = int(time.time()) + 60 * minutes
            threading.Thread(target=self._read, args=(self.process,), daemon=True).start()
            threading.Thread(target=self._watch, args=(self.process,), daemon=True).start()

    def _read(self, proc):
        candidate = None
        with proc.stdout as pipe:
            for line in pipe:
                hit = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", line)
                if hit:
                    candidate = hit.group()
                if candidate and "Registered tunnel connection" in line:
                    # Looking up a newly allocated host too soon can cache a negative DNS result.
                    time.sleep(10)
                    with self.lock:
                        if self.process is proc:
                            self.candidate = candidate
                    candidate = None

    def _watch(self, proc):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            with self.lock:
                if self.process is not proc:
                    return
                candidate = self.candidate
            if candidate:
                try:
                    with urlopen(candidate + "/health", timeout=4) as response:
                        ready = json.load(response).get("agent_only") is True
                    if ready:
                        with self.lock:
                            if proc is self.process:
                                self.url = candidate
                        break
                except (OSError, ValueError):
                    pass
            time.sleep(2)
        with self.lock:
            if proc is not self.process:
                return
            if not self.url:
                self.stop()
                self.error = "외부 HTTPS 연결을 확인하지 못했습니다. 주소를 새로 발급해 주세요."
                return
        try:
            proc.wait(timeout=max(0, self.until - time.time()))
        except subprocess.TimeoutExpired:
            with self.lock:
                if self.process is proc:
                    self.stop()

    def stop(self):
        with self.lock:
            proc, self.process = self.process, None
            self.candidate, self.url, self.until = None, None, 0
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
