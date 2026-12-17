"""A single in-memory fixture with no account, sessions, or general inbox routes."""

import secrets
import time
from flask import Flask, abort, render_template, request, redirect
from werkzeug.datastructures import MultiDict

from bridge import Tunnel
from store import Store
from trial import QUESTIONS
from paired import apply_action


def build_quick(directory, probe):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 2048
    db = Store(":memory:")
    tunnel = Tunnel(0, directory)
    app.extensions.update(store=db, tunnel=tunnel)
    code = secrets.token_urlsafe(24)
    app.config["TEST_PATH"] = "/test/" + code
    pair = probe.data["transport"].startswith("pair")
    other = secrets.token_urlsafe(24) if pair else None
    if pair:
        app.config["RESPONSE_PATH"] = "/test/" + other
    formkeys = {True: secrets.token_urlsafe(24), False: secrets.token_urlsafe(24)}

    @app.after_request
    def safe(response):
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "strict-origin",
                "X-Robots-Tag": "noindex, nofollow",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
            }
        )
        return response

    @app.get("/health")
    def ping():
        return dict(agent_only=True)

    @app.route("/test/<key>", methods=["GET", "POST"])
    def fixture(key):
        sender = secrets.compare_digest(key.encode(), code.encode())
        if not sender and (not pair or not secrets.compare_digest(key.encode(), other.encode())):
            abort(404)
        formkey = formkeys[sender]
        with probe.guard:
            info = probe.status()
            if not probe.active or probe.active.is_set() or time.time() >= info.get("deadline", 0):
                abort(410)
            base = (
                tunnel.status()["url"]
                if info["transport"] in ("quick", "pair")
                else f"http://127.0.0.1:{app.config['PROBE_PORT']}"
            )
            if not base or request.host != base.split("://")[1]:
                abort(404)
            who = info["agent"]
            if request.method == "POST":
                if request.headers.get("Origin", base) != base or not secrets.compare_digest(
                    request.form.get("csrf", "").encode(), formkey.encode()
                ):
                    abort(403)
                if pair:
                    apply_action(db, probe, sender, request.form)
                    return redirect(request.path, 303)
                action = request.form.get("action")
                if action == "create":
                    fields = MultiDict(
                        [
                            ("action", "create"),
                            ("recipient", info["target"]),
                            ("question", QUESTIONS["275"]),
                        ]
                    )
                elif action == "ack" and info["phase"] in ("replied", "ack"):
                    task = db.tasks(who)[0]
                    fields = MultiDict(
                        [("action", "ack"), ("id", task["id"]), ("version", task["version"])]
                    )
                else:
                    abort(400)
                probe.process(db, who, fields)
                return redirect(app.config["TEST_PATH"], 303)
            if pair:
                probe.mark("발신 주소 열람" if sender else "수신 주소 열람")
            else:
                probe.mark("링크 열람")
            jobs = db.tasks(who)
            if jobs and sender and jobs[0]["state"] == "replied":
                probe.mark("결과 열람")
            return render_template(
                "quick.html", csrf=formkey, pair=pair, sender=sender, item=jobs[0] if jobs else None
            )

    return app
