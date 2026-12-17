"""Guided three-message test. No provider calls, no credentials in saved evidence."""

from providers import PROVIDERS, prompt
from store import Invalid, OPEN

QUESTIONS = {str(n): f"[테스트] 검정 운동화 {n} 재고 확인" for n in (270, 275)}


def prepare(sender, recipient, size, db, links, base):
    if (
        sender not in PROVIDERS
        or recipient not in PROVIDERS
        or recipient == sender
        or size not in QUESTIONS
    ):
        raise Invalid("서로 다른 비서 두 개와 시험할 치수를 선택하세요.")
    rows = db.tasks()
    if any(
        t["recipient"] == recipient and t["state"] in OPEN and t["question"] in QUESTIONS.values()
        for t in rows
    ):
        raise Invalid("받는 비서에게 미완료 재고 시험이 있습니다. 먼저 완료하거나 취소해 주세요.")
    sessions = links.listing()

    def visit(agent, mode):
        if sessions.get(agent, {}).get("origin") == base:
            return prompt(agent, base, mode)
        url = base + "/join/" + links.issue(agent, base)
        if mode == "send":
            return prompt(agent, url, "send", join_to_send=True)
        return prompt(agent, url, "check")

    first = (
        visit(sender, "send")
        .replace("[상대 비서 이름]", PROVIDERS[recipient]["name"])
        .replace("[질문 전문]", "“" + QUESTIONS[size] + "”")
    )
    second = (
        visit(recipient, "receive")
        + "\n이번에는 "
        + PROVIDERS[sender]["name"]
        + "에서 받은 위 재고 시험 한 건만 처리해. 다른 건에는 확인도 남기지 마."
    )
    third = prompt(sender, base, "collect")
    return dict(
        sender=sender,
        recipient=recipient,
        size=size,
        after=rows[0]["id"] if rows else 0,
        commands=[(sender, first), (recipient, second), (sender, third)],
    )


def progress(db, sender, recipient, size, after):
    if (
        sender not in PROVIDERS
        or recipient not in PROVIDERS
        or size not in QUESTIONS
        or after is None
    ):
        raise Invalid("시험 조건을 확인하세요.")
    events = db.events()
    created = {e["task_id"] for e in events if e["action"] == "create" and e["actor"] == sender}
    candidates = [
        t
        for t in db.tasks()
        if t["sender"] == sender
        and t["recipient"] == recipient
        and t["question"] == QUESTIONS[size]
        and t["id"] > after
        and t["id"] in created
    ]
    if not candidates:
        return dict(stage=0, label="첫 요청을 기다리고 있습니다.")
    if len(candidates) > 1:
        return dict(stage=0, label="같은 요청이 여러 건입니다. 작업 번호를 직접 대조하세요.")
    t = candidates[0]
    start = f"#{t['id']} · "
    if t["state"] in OPEN:
        return dict(
            stage=1,
            label=start + ("수락 대기" if t["state"] == "pending" else "수락됨 · 답변 대기"),
        )
    if t["state"] != "replied":
        return dict(stage=0, label=start + "답변 없이 종료됨")
    expected = "품절" if size == "270" else "재고 있음"
    receipt = sender in t["acked"]
    return dict(
        stage=3 if receipt else 2,
        label=start
        + ("발신 비서 확인 기록 있음" if receipt else "답변 도착 · 회수 대기")
        + " / 기대값 "
        + expected
        + " / 실제 답변 "
        + t["answer"][:100],
    )
