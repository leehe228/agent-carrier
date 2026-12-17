"""A per-attempt receipt keeps a second tab in the same role from claiming success."""

from flask import current_app, flash, jsonify, redirect, render_template, request, session
from itsdangerous import BadSignature, URLSafeSerializer

from store import Conflict, Forbidden, Invalid

LABELS = {
    "working": "진행 중",
    "done": "완료",
    "released": "선점 해제",
    "uncertain": "결과 불명",
}
ACTIONS = {"claim", "claim_check", "claim_done", "claim_release", "claim_uncertain"}


def _receipt(actor, key, version, checked=False):
    # A fresh login rotates the CSRF value. The token never appears in a URL or inbox.
    signer = URLSafeSerializer(current_app.secret_key, salt="carrier-attempt-v1")
    return signer.dumps([actor, key, version, session["csrf"], checked])


def _verify(actor, key, version, receipt):
    signer = URLSafeSerializer(current_app.secret_key, salt="carrier-attempt-v1")
    try:
        data = signer.loads(receipt)
    except BadSignature:
        raise Forbidden("이번 선점 화면이 필요합니다. 상태를 추측하지 마세요.") from None
    if data[:4] != [actor, key, version, session["csrf"]]:
        raise Forbidden("같은 비서의 다른 작업이나 세션에서 사용할 수 없습니다.")
    return data[4]


def _response(actor, result, message):
    if request.accept_mimetypes.best == "application/json":
        return jsonify(result)
    if actor == "owner":
        flash(message)
        return redirect("/#claims", 303)
    return render_template("claim.html", item=result, message=message, role=actor, labels=LABELS)


def handle_claim(db, actor, action):
    form = request.form
    key = form.get("claim_key")
    if action not in ACTIONS:
        raise Invalid("지원하지 않는 동작입니다.")
    if action == "claim":
        item = db.claim(actor, key)
        if not item["acquired"]:
            return _response(actor, item, "새로 선점하지 못했습니다. 중복 작업을 중단하세요.")
        item["receipt"] = _receipt(actor, item["key"], item["version"])
        return _response(actor, item, "이번 실행이 새로 선점했습니다. 행동 직전에 상태를 확인하세요.")

    version = form.get("version", type=int)
    checked = None
    if actor == "owner":
        if action == "claim_check" or form.get("verified") != "yes":
            raise Invalid("담당 비서와 실제 처리 결과를 먼저 확인하세요.")
    else:
        checked = _verify(actor, key, version, form.get("receipt", ""))
        if action == "claim_check":
            item = db.check_claim(actor, key, version)
            item.update(checked=True, receipt=_receipt(actor, key, version, True))
            return _response(actor, item, "키·담당자·버전이 일치합니다. 실제 발송 권한은 없습니다.")
        if action == "claim_done" and not checked:
            raise Conflict("완료 기록 전에 상태 확인이 필요합니다.")

    item = db.finish_claim(actor, key, version, action[len("claim_"):], checked=checked)
    return _response(actor, item, f"{item['key']} · {LABELS[item['state']]} 상태로 기록했습니다.")
