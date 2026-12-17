"""Agent Carrier, personal pilot. Two distinct WSGI listeners share one store."""

import argparse
import os
from flask.sessions import SecureCookieSessionInterface
import secrets
import signal
import trial
import action_guard
from instructions import instructions
from probe import Probe
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from waitress import create_server
from werkzeug.exceptions import HTTPException

from bridge import Links, Tunnel, SESSION_SECONDS
from providers import PROVIDERS, prompt
from store import Store, Conflict, Invalid, Forbidden, OPEN

STATES = dict(
    pending="수락 대기",
    accepted="진행 중",
    replied="답변 도착",
    rejected="수행 불가",
    resolved="직접 해결",
    cancelled="취소됨",
    expired="기한 만료",
)
EVENTS = dict(
    seed="테스트 요청 등록",
    create="요청 등록",
    accept="수락",
    reply="답변 제출",
    reject="거절",
    resolve="직접 해결",
    cancel="취소",
    expire="만료",
    ack="확인",
)
NAMES = {k: v["name"] for k, v in PROVIDERS.items()}
NAMES.update(owner="나", system="Carrier")
KST = timezone(timedelta(hours=9))


class FormSession(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        return getattr(g, "external", False)


def due(task):
    """Next actor and purpose. Reading the page alone never completes an action."""
    if task["state"] in OPEN:
        return task["recipient"], "receive"
    target = task["sender"] if task["state"] in ("replied", "rejected") else task["recipient"]
    if target not in task["acked"]:
        return target, "collect" if target == task["sender"] else "receive"
    return None, None


def build(directory, port, guest_port, sandbox=None):
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = Store(str(directory / "workspace.sqlite"))
    links = Links(directory / "links.sqlite")
    tunnel = Tunnel(guest_port, directory)
    app = Flask(__name__)
    app.session_interface = FormSession()
    app.config.update(
        SECRET_KEY=secrets.token_bytes(32),
        MAX_CONTENT_LENGTH=32000,
        SESSION_COOKIE_NAME="probe_forms" if sandbox else "carrier_forms",
        SESSION_COOKIE_SAMESITE="Lax",
    )
    app.extensions.update(links=links, store=db, tunnel=tunnel)

    cookie_name = "probe_agent" if sandbox else "carrier_agent"
    if not sandbox:
        probe = Probe(build, guests)
        app.extensions["probe"] = probe

    @app.template_filter("stamp")
    def stamp(seconds):
        return (
            datetime.fromtimestamp(seconds, KST).strftime("%m.%d %H:%M:%S")
            if seconds
            else "아직 없음"
        )

    @app.before_request
    def scope():
        g.external = bool(request.environ.get("carrier.guest"))
        g.tunnel = tunnel.status()
        if g.external:
            # Only the separate agent listener can set carrier.guest. Never trust forwarding headers.
            g.origin = g.tunnel["url"] or (tunnel.candidate if request.endpoint == "ping" else None)
            if not g.origin or request.headers.get("Host") != g.origin[8:]:
                abort(404)
            if request.endpoint not in ("static", "pair", "inbox", "submit", "snapshot", "ping"):
                abort(404)
        else:
            local_port = app.config.get("PROBE_PORT", port)
            if sandbox and request.endpoint not in (
                "static",
                "pair",
                "inbox",
                "submit",
                "snapshot",
                "ping",
            ):
                abort(404)
            if request.host not in (f"127.0.0.1:{local_port}", f"localhost:{local_port}"):
                abort(403)
            g.origin = "http://" + request.host
        if request.endpoint == "static":
            return
        if request.method == "POST":
            if request.headers.get("Origin", g.origin) != g.origin:
                abort(403)
            token = session.get("csrf")
            if not token or not secrets.compare_digest(
                token.encode(), request.form.get("csrf", "").encode()
            ):
                abort(403)
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)

    @app.after_request
    def headers(response):
        response.headers.update(
            {
                "Content-Security-Policy": "default-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'",
                "Referrer-Policy": "strict-origin",
                "X-Content-Type-Options": "nosniff",
                "X-Robots-Tag": "noindex, nofollow",
                "Cache-Control": "no-store",
            }
        )
        return response

    @app.context_processor
    def context():
        return dict(
            providers=PROVIDERS,
            instructions=instructions,
            claim_labels=action_guard.LABELS,
            names=NAMES,
            states=STATES,
            events_dict=EVENTS,
            due=due,
            csrf=session.get("csrf"),
            gateway=getattr(g, "tunnel", {}),
            prompt=prompt,
            base=getattr(g, "tunnel", {}).get("url") or getattr(g, "origin", ""),
            open_states=OPEN,
            sandbox=sandbox.status() if sandbox else None,
        )

    @app.errorhandler(Invalid)
    @app.errorhandler(Forbidden)
    @app.errorhandler(Conflict)
    @app.errorhandler(HTTPException)
    def failed(exc):
        if isinstance(exc, HTTPException):
            code, reason = exc.code, "주소나 연결 상태를 다시 확인해 주세요."
        else:
            code = 409 if isinstance(exc, Conflict) else 403 if isinstance(exc, Forbidden) else 400
            reason = str(exc)
        return render_template("notice.html", code=code, reason=reason), code

    def agent(visit=False):
        result = links.verify(request.cookies.get(cookie_name, ""), g.origin, visit)
        if sandbox and visit:
            sandbox.mark("수신함 열람")
        return result

    @app.get("/health")
    def ping():
        return jsonify(service="Agent Carrier", agent_only=g.external)

    def panel(actor):
        tasks = db.tasks(actor)
        queue = {k: [] for k in PROVIDERS}
        for t in tasks:
            target, mode = due(t)
            if target:
                queue[target].append((t["id"], mode))
        if actor != "owner":
            tasks.sort(
                key=lambda t: (
                    due(t)[0] != actor,
                    t["state"] not in ("resolved", "cancelled", "expired"),
                )
            )
        live = {
            k: v for k, v in links.listing().items() if v["origin"] == (g.tunnel["url"] or g.origin)
        }
        return render_template(
            "panel.html",
            actor=actor,
            owner=actor == "owner",
            tasks=tasks,
            claims=[] if sandbox else db.claims(actor),
            memories=db.memories(actor),
            journal=db.events(actor)[:50],
            agents=live,
            queue=queue,
            pending=links.pending(),
            single=probe.status() if actor == "owner" else None,
            key=secrets.token_urlsafe(20),
        )

    @app.get("/")
    def home():
        return panel("owner")

    @app.route("/probe", methods=["GET", "POST"])
    def probe_page():
        if request.method == "POST":
            action = request.form.get("action")
            if action == "start":
                probe.start(
                    request.form.get("agent"),
                    request.form.get("transport"),
                    request.form.get("target"),
                )
            elif action in ("stop", "compare") and request.form.get("run"):
                if not probe.finish(
                    request.form["run"],
                    request.form.get("word", "") if action == "compare" else None,
                ):
                    flash("단어가 일치하지 않습니다. 비서가 보낸 답을 다시 확인하세요.")
            else:
                abort(400)
            return redirect("/probe", 303)
        return render_template("probe.html", info=probe.status(show_prompt=True))

    @app.get("/probe/status")
    def probe_status():
        return jsonify(probe.status())

    @app.post("/trial")
    def trial_page():
        if g.tunnel["starting"]:
            raise Conflict("외부 연결 확인 후 다시 시도하세요.")
        plan = trial.prepare(
            request.form.get("sender"),
            request.form.get("recipient"),
            request.form.get("size"),
            db,
            links,
            g.tunnel["url"] or g.origin,
        )
        return render_template("trial.html", **plan)

    @app.get("/trial/status")
    def trial_status():
        return jsonify(
            trial.progress(
                db,
                request.args.get("sender"),
                request.args.get("recipient"),
                request.args.get("size"),
                request.args.get("after", type=int),
            )
        )

    @app.post("/gateway")
    def gateway():
        if request.form.get("mode") == "start":
            tunnel.start()
        else:
            tunnel.stop()
        return redirect("/", 303)

    @app.post("/connect/<name>")
    def connect(name):
        if name not in PROVIDERS:
            abort(404)
        if request.form.get("mode") == "revoke":
            links.revoke(name)
            flash(NAMES[name] + " 연결 및 미사용 링크를 해제했습니다.")
            return redirect("/", 303)
        if g.tunnel["starting"]:
            raise Conflict("외부 주소를 준비 중입니다. 잠시 후 연결 문구를 발급하세요.")
        origin = g.tunnel["url"] or g.origin
        ticket = links.issue(name, origin)
        url = origin + url_for("pair", token=ticket)
        return render_template("connect.html", name=name, link=url)

    @app.route("/join/<token>", methods=["GET", "POST"])
    def pair(token):
        name, sid = links.exchange(token, g.origin, request.method == "POST")
        if sandbox:
            sandbox.mark("연결 승인" if sid else "링크 열람")
        if not sid:
            return render_template("join.html", name=name)
        session.clear()
        session["csrf"] = secrets.token_urlsafe(24)
        response = redirect("/inbox", 303)
        response.set_cookie(
            cookie_name,
            sid,
            max_age=SESSION_SECONDS,
            secure=g.external,
            httponly=True,
            samesite="Lax",
        )
        return response

    @app.get("/inbox")
    def inbox():
        return panel(agent(visit=True))

    @app.get("/api/v1/inbox")
    def snapshot():
        actor = agent(visit=True)
        return jsonify(
            agent=actor,
            tasks=db.tasks(actor),
            claims=[] if sandbox else db.claims(actor),
            memories=db.memories(actor),
            events=db.events(actor),
            csrf=session["csrf"],
        )

    def mutate(actor):
        f = request.form
        action = f.get("action")
        if sandbox:
            result = sandbox.process(db, actor, f)
            message = (
                "모의 답변을 확인하세요." if action == "create" else "답변 확인이 기록됐습니다."
            )
        elif action in action_guard.ACTIONS:
            return action_guard.handle_claim(db, actor, action)
        elif action == "create":
            sender = f.get("sender") if actor == "owner" else actor
            result = db.create(
                sender,
                f.get("recipient"),
                f.get("question"),
                f.get("key"),
                f.get("ttl", type=int) if "ttl" in f else 86400,
                seeded=actor == "owner",
            )
            message = f"요청 #{result['id']}을 등록했습니다."
        elif action == "remember":
            result = db.remember(
                actor,
                f.get("name"),
                f.get("value"),
                f.getlist("audience"),
                f.get("version", type=int),
            )
            message = "공유 메모리를 저장했습니다." if result["value"] else "메모리를 삭제했습니다."
        else:
            result = db.act(
                actor,
                f.get("id", type=int),
                f.get("version", type=int),
                action,
                f.get("answer", ""),
            )
            message = f"#{result['id']} · {EVENTS[action]} 완료"
        if request.accept_mimetypes.best == "application/json":
            return jsonify(result)
        flash(message)
        return redirect("/" if actor == "owner" else "/inbox", 303)

    @app.post("/owner/submit")
    def owner_submit():
        return mutate("owner")

    @app.post("/submit")
    def submit():
        return mutate(agent())

    return app


def guests(app):
    def listener(environ, start_response):
        environ["carrier.guest"] = True
        return app(environ, start_response)

    return listener


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=".carrier")
    parser.add_argument("--port", type=int, default=18746)
    parser.add_argument("--agent-port", type=int, default=0)
    args = parser.parse_args()
    app = build(args.data, args.port, args.agent_port)
    opts = dict(
        map={}, host="127.0.0.1", max_request_body_size=32768, channel_timeout=30, threads=5
    )
    owner = create_server(app, port=args.port, **opts)
    guest = create_server(guests(app), port=args.agent_port, **opts)
    tunnel = app.extensions["tunnel"]
    tunnel.port = int(guest.effective_port)
    # One Waitress I/O loop serves both listeners, with separate WSGI entry points.
    print(f"Agent Carrier  http://127.0.0.1:{args.port}", flush=True)
    signal.signal(signal.SIGTERM, lambda *_: exit_clean())
    try:
        owner.run()
    finally:
        app.extensions["probe"].finish()
        tunnel.stop()
        guest.task_dispatcher.shutdown()
        guest.close()
        owner.close()


def exit_clean():
    raise SystemExit(0)


if __name__ == "__main__":
    main()
