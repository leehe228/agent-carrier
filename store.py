"""Single-workspace task ledger. Caller authenticates the actor before each call."""

import json
import re
import sqlite3
import threading
import time
from contextlib import contextmanager


class Invalid(ValueError):
    """Malformed submission."""


class Conflict(Exception):
    """A stale version, duplicate key with changed data or invalid state transition."""


class Forbidden(Exception):
    """The caller cannot see this record or perform this action."""


AGENTS = ("dots", "muse", "duet", "pickle")
OPEN = ("pending", "accepted")
TRANSITIONS = {
    "accept": (("pending",), "accepted"),
    "reply": (("accepted",), "replied"),
    "reject": (OPEN, "rejected"),
    "resolve": (OPEN, "resolved"),
    "cancel": (OPEN, "cancelled"),
}


def _actor(actor, owner=True):
    if actor not in AGENTS and not (owner and actor == "owner"):
        raise Forbidden("이 비서는 접근할 수 없습니다.")


def _text(value, limit, optional=False):
    if not isinstance(value, str) or "\0" in value or len(value) > limit:
        raise Invalid(f"입력값은 {limit}자 이내의 텍스트여야 합니다.")
    value = value.strip()
    if not optional and not value:
        raise Invalid("필수 항목을 입력해 주세요.")
    return value


def _integer(value, minimum=1, maximum=2**63 - 1):
    if type(value) is not int or not minimum <= value <= maximum:
        raise Invalid("번호, 버전 또는 기한을 확인해 주세요.")


def _claim_key(key):
    if isinstance(key, str):
        key = key.strip()
        if key.isascii() and re.fullmatch(r"[a-z0-9][a-z0-9._:-]{2,95}", key.lower()):
            return key.lower()
    raise Invalid("작업 키는 영문 또는 숫자로 시작하는 3~96자의 영문, 숫자, . _ : - 조합이어야 합니다.")


class Store:
    def __init__(self, path):
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, timeout=10, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(
            """
            PRAGMA foreign_keys = ON;
            PRAGMA secure_delete = ON;
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender TEXT NOT NULL, recipient TEXT NOT NULL,
                question TEXT NOT NULL, request_key TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending',
                version INTEGER NOT NULL DEFAULT 1,
                answer TEXT NOT NULL DEFAULT '',
                created INTEGER NOT NULL, updated INTEGER NOT NULL, expires INTEGER NOT NULL,
                UNIQUE(sender, request_key)
            );
            CREATE INDEX IF NOT EXISTS task_expiry ON tasks(state, expires);
            CREATE TABLE IF NOT EXISTS task_log (
                task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
                actor TEXT NOT NULL, action TEXT NOT NULL,
                version INTEGER NOT NULL, created INTEGER NOT NULL,
                UNIQUE(task_id, version, actor, action)
            );
            CREATE TABLE IF NOT EXISTS memories (
                version INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE, value TEXT NOT NULL, audience TEXT NOT NULL,
                author TEXT NOT NULL, updated INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS claims (
                version INTEGER PRIMARY KEY AUTOINCREMENT,
                key TEXT NOT NULL UNIQUE, holder TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('working','done','released','uncertain')),
                updated INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS action_checks (
                version INTEGER PRIMARY KEY REFERENCES claims(version) ON DELETE CASCADE
            );
        """
        )

    def close(self):
        with self._lock:
            self._db.close()

    @contextmanager
    def _transaction(self):
        # The Python lock protects this connection. BEGIN IMMEDIATE serializes
        # version checks and writes across separate processes using the file.
        with self._lock, self._db as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            rows = db.execute(
                "SELECT id,version FROM tasks WHERE state IN ('pending','accepted') AND expires<=?",
                (now,),
            ).fetchall()
            for row in rows:
                db.execute(
                    "UPDATE tasks SET state='expired', version=version+1, updated=? WHERE id=?",
                    (now, row["id"]),
                )
                self._event(db, row["id"], "system", "expire", row["version"] + 1, now)
            if rows:
                # Expiry is authoritative even if an incoming stale write is refused.
                db.commit()
                db.execute("BEGIN IMMEDIATE")
            yield db, now

    @staticmethod
    def _event(db, task_id, actor, action, version, now):
        db.execute(
            "INSERT INTO task_log(task_id,actor,action,version,created) VALUES(?,?,?,?,?)",
            (task_id, actor, action, version, now),
        )

    @staticmethod
    def _task(db, row):
        task = dict(row)
        del task["request_key"]
        task["acked"] = [
            r["actor"]
            for r in db.execute(
                "SELECT actor FROM task_log WHERE task_id=? AND version=? AND action='ack' ORDER BY rowid",
                (row["id"], row["version"]),
            )
        ]
        return task

    def create(self, sender, recipient, question, key, ttl=86400, *, seeded=False):
        _actor(sender, owner=False)
        _actor(recipient, owner=False)
        if sender == recipient:
            raise Invalid("다른 비서에게 요청해 주세요.")
        question, key = _text(question, 2000), _text(key, 128)
        _integer(ttl, maximum=604800)
        with self._transaction() as (db, now):
            row = db.execute(
                "SELECT * FROM tasks WHERE sender=? AND request_key=?", (sender, key)
            ).fetchone()
            if row:
                if (row["recipient"], row["question"], row["expires"] - row["created"]) != (
                    recipient,
                    question,
                    ttl,
                ):
                    raise Conflict("이미 다른 요청에 사용한 제출 키입니다.")
                return self._task(db, row)
            task_id = db.execute(
                """INSERT INTO tasks(sender,recipient,question,request_key,created,updated,expires)
                   VALUES(?,?,?,?,?,?,?)""",
                (sender, recipient, question, key, now, now, now + ttl),
            ).lastrowid
            self._event(
                db, task_id, "owner" if seeded else sender, "seed" if seeded else "create", 1, now
            )
            return self._task(
                db, db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            )

    def act(self, actor, task_id, version, action, answer=""):
        _actor(actor)
        _integer(task_id)
        _integer(version)
        if not isinstance(action, str) or (action not in TRANSITIONS and action != "ack"):
            raise Invalid("지원하지 않는 동작입니다.")
        with self._transaction() as (db, now):
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row or actor not in ("owner", row["sender"], row["recipient"]):
                raise Forbidden("해당 요청에 접근할 수 없습니다.")
            if action in ("resolve", "cancel"):
                allowed = (row["sender"], "owner")
            elif action == "ack":
                allowed = (row["sender"], row["recipient"])
            else:
                allowed = (row["recipient"],)
            if actor not in allowed:
                raise Forbidden("이 동작은 허용되지 않습니다.")
            if version != row["version"]:
                raise Conflict("요청 상태가 변경되었습니다. 수신함을 다시 확인해 주세요.")
            if action == "ack":
                task = self._task(db, row)
                if actor not in task["acked"]:
                    self._event(db, task_id, actor, action, version, now)
                    task["acked"].append(actor)
                return task
            states, target = TRANSITIONS[action]
            if row["state"] not in states:
                raise Conflict("현재 상태에서는 처리할 수 없습니다.")
            answer = (
                _text(answer, 2000, optional=action != "reply")
                if action in ("reply", "reject")
                else ""
            )
            db.execute(
                "UPDATE tasks SET state=?, version=version+1, answer=?, updated=? WHERE id=?",
                (target, answer, now, task_id),
            )
            self._event(db, task_id, actor, action, version + 1, now)
            return self._task(
                db, db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            )

    def tasks(self, actor="owner"):
        _actor(actor)
        with self._transaction() as (db, _):
            return [
                self._task(db, row)
                for row in db.execute(
                    "SELECT * FROM tasks WHERE ?='owner' OR ? IN (sender,recipient) ORDER BY id DESC",
                    (actor, actor),
                )
            ]

    def events(self, actor="owner"):
        _actor(actor)
        with self._transaction() as (db, _):
            return [
                dict(row)
                for row in db.execute(
                    """SELECT l.* FROM task_log l JOIN tasks t ON t.id=l.task_id
                   WHERE ?='owner' OR ? IN (t.sender,t.recipient) ORDER BY l.rowid DESC""",
                    (actor, actor),
                )
            ]

    def remember(self, actor, name, value, audience, version=0):
        _actor(actor)
        name, value = _text(name, 80), _text(value, 1000, optional=True)
        _integer(version, minimum=0)
        if not isinstance(audience, (list, tuple)) or any(a not in AGENTS for a in audience):
            raise Invalid("공유 대상을 확인해 주세요.")
        audience = list(dict.fromkeys(audience))
        with self._transaction() as (db, now):
            row = db.execute("SELECT * FROM memories WHERE name=?", (name,)).fetchone()
            if row and actor not in ("owner", row["author"]):
                raise Forbidden("작성자와 사용자만 수정할 수 있습니다.")
            if version != (row["version"] if row else 0):
                raise Conflict("공유 메모리가 변경되었습니다. 새로고침 후 다시 시도해 주세요.")
            author = row["author"] if row else actor
            if value:
                # Global revisions prevent stale form writes after delete and recreate.
                version = db.execute(
                    """INSERT OR REPLACE INTO memories(name,value,audience,author,updated)
                       VALUES(?,?,?,?,?)""",
                    (name, value, json.dumps(audience), author, now),
                ).lastrowid
            else:
                if not row:
                    raise Invalid("저장할 내용을 입력해 주세요.")
                db.execute("DELETE FROM memories WHERE name=?", (name,))
                audience = []
            return dict(
                name=name,
                value=value,
                audience=audience,
                author=author,
                version=version,
                updated=now,
            )

    def memories(self, actor="owner"):
        _actor(actor)
        with self._transaction() as (db, _):
            result = []
            for row in db.execute("SELECT * FROM memories ORDER BY version DESC"):
                entry = dict(row)
                entry["audience"] = json.loads(entry["audience"])
                if actor in ("owner", entry["author"]) or actor in entry["audience"]:
                    result.append(entry)
            return result

    @staticmethod
    def _write_claim(db, key, holder, state, now):
        # Keep only the latest state per key. A global revision also prevents
        # a stale browser tab from completing a new claim after a workspace reset.
        version = db.execute(
            "INSERT OR REPLACE INTO claims(key,holder,state,updated) VALUES(?,?,?,?)",
            (key, holder, state, now),
        ).lastrowid
        return dict(key=key, holder=holder, state=state, version=version, updated=now)

    def claim(self, actor, key):
        """Permit execution only when this call returns acquired=True, even on retry."""
        _actor(actor, owner=False)
        key = _claim_key(key)
        with self._transaction() as (db, now):
            row = db.execute("SELECT * FROM claims WHERE key=?", (key,)).fetchone()
            if row and row["state"] != "released":
                return dict(row, acquired=False)
            return dict(self._write_claim(db, key, actor, "working", now), acquired=True)

    def claim_status(self, actor, key):
        _actor(actor)
        key = _claim_key(key)
        with self._transaction() as (db, _):
            row = db.execute("SELECT * FROM claims WHERE key=?", (key,)).fetchone()
            return dict(row) if row else None

    def claims(self, actor):
        """All workspace agents see claim keys. Use opaque, non-sensitive IDs."""
        _actor(actor)
        with self._transaction() as (db, _):
            return [
                dict(row)
                for row in db.execute("SELECT * FROM claims ORDER BY updated DESC, version DESC")
            ]

    def check_claim(self, actor, key, version):
        """Only one execution may cross the pre-action checkpoint per claim."""
        _actor(actor, owner=False)
        key = _claim_key(key)
        _integer(version)
        with self._transaction() as (db, _):
            row = db.execute("SELECT * FROM claims WHERE key=?", (key,)).fetchone()
            if not row or row["version"] != version or row["state"] != "working":
                raise Conflict("선점 상태가 바뀌었습니다. 실행하지 마세요.")
            if row["holder"] != actor:
                raise Forbidden("이번 작업 담당자만 확인할 수 있습니다.")
            if not db.execute(
                "INSERT OR IGNORE INTO action_checks(version) VALUES(?)", (version,)
            ).rowcount:
                raise Conflict("이미 행동 직전 확인을 마쳤습니다. 중복 실행하지 마세요.")
            return dict(row)

    def finish_claim(self, actor, key, version, action, *, checked=None):
        """Only the owner can resolve an uncertain external outcome after verification."""
        _actor(actor)
        key = _claim_key(key)
        _integer(version)
        if action not in ("done", "release", "uncertain"):
            raise Invalid("지원하지 않는 작업 처리 방식입니다.")
        with self._transaction() as (db, now):
            row = db.execute("SELECT * FROM claims WHERE key=?", (key,)).fetchone()
            if not row or row["version"] != version:
                raise Conflict("작업 상태가 변경되었습니다. 새로고침 후 다시 확인해 주세요.")
            if actor not in ("owner", row["holder"]):
                raise Forbidden("작업을 선점한 비서와 사용자만 처리할 수 있습니다.")
            if checked is not None:
                passed = db.execute(
                    "SELECT 1 FROM action_checks WHERE version=?", (version,)
                ).fetchone()
                if bool(passed) != checked:
                    raise Conflict("이전 단계의 화면입니다. 담당자와 실제 결과를 확인하세요.")
            if row["state"] == "uncertain":
                if actor != "owner":
                    raise Forbidden("결과가 불확실합니다. 사용자가 직접 확인해야 합니다.")
                if action == "uncertain":
                    raise Conflict("완료 또는 해제를 선택해 주세요.")
            elif row["state"] != "working":
                raise Conflict("이미 처리한 작업입니다.")
            state = "released" if action == "release" else action
            return self._write_claim(db, key, row["holder"], state, now)

    def clear(self):
        with self._transaction() as (db, _):
            db.execute("DELETE FROM tasks")  # Task log entries cascade.
            db.execute("DELETE FROM memories")
            db.execute("DELETE FROM claims")
