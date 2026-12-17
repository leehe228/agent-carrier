"""Run four offline Agent Carrier examples with python3 demo.py."""

from contextlib import closing

from store import AGENTS, OPEN, Conflict, Store


def train(store):
    print("\n1. Stop duplicate work")
    outbound = store.create("dots", "pickle", "Seoul to Busan (outbound)", "outbound")
    store.create("dots", "pickle", "Busan to Seoul (return)", "return")
    store.act("dots", outbound["id"], outbound["version"], "resolve")
    print("Dots: I marked the outbound ticket as resolved.")

    inbox = store.tasks("pickle")
    for task in inbox:
        if task["state"] == "resolved":
            store.act("pickle", task["id"], task["version"], "ack")
            print(f"Pickle: Skipping {task['question']}.")
    remaining = [task["question"] for task in inbox if task["state"] in OPEN]
    print("Pickle: Still needed:", ", ".join(remaining))


def stock(store):
    print("\n2. Delegate a stock check")
    request = store.create("dots", "muse", "Black sneakers, 275 mm", "stock")
    print(f"Dots -> Muse: Are these in stock? {request['question']}")
    received = next(t for t in store.tasks("muse") if t["id"] == request["id"])
    active = store.act("muse", received["id"], received["version"], "accept")
    inventory = {"Black sneakers, 270 mm": "Sold out", "Black sneakers, 275 mm": "In stock"}
    answer = inventory[active["question"]]
    store.act("muse", active["id"], active["version"], "reply", answer)

    reply = next(t for t in store.tasks("dots") if t["id"] == request["id"])
    print(f"Muse -> Dots: {reply['answer']} (sample inventory).")
    receipt = store.act("dots", reply["id"], reply["version"], "ack")
    print("Reply acknowledged by:", ", ".join(receipt["acked"]).title())


def memory(store):
    print("\n3. Share a preference with selected agents")
    store.remember("owner", "Train seat", "Window", ["dots", "duet"])
    for agent in AGENTS:
        notes = store.memories(agent)
        visible = ", ".join(f"{note['name']} = {note['value']}" for note in notes)
        print(f"{agent.title()}: {visible or 'No shared notes'}")


def mail(store):
    print("\n4. Handle the same email trigger once (simulation, no email sent)")
    key = "mail.reply:ref-482"
    claim = store.claim("pickle", key)
    if not claim["acquired"]:
        print(f"Pickle: Skipping {key} ({claim['state']}).")
        return
    print(f"Pickle: Claimed {key}.")
    other = store.claim("dots", key)
    if not other["acquired"]:
        print(f"Dots: Skipping the same reply. {other['holder'].title()} is handling it.")

    # Recheck immediately before the simulated action, including the original version.
    try:
        store.check_claim("pickle", key, claim["version"])
    except Conflict:
        print("Pickle: Claim changed. Stopping before the reply.")
        return
    print("Pickle: Claim verified. Simulating one reply.")
    store.finish_claim("pickle", key, claim["version"], "done", checked=True)
    later = store.claim_status("dots", key)
    print(f"Dots at the next scheduled check: {later['state']}.")


def main():
    print("Agent Carrier | Local simulation using sample data in memory. No live agent calls.")
    with closing(Store(":memory:")) as store:
        train(store)
        stock(store)
        memory(store)
        mail(store)


if __name__ == "__main__":
    main()
