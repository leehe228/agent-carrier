# Agent Carrier

[한국어](README.ko.md) · [MIT License](LICENSE) · [How it works](#how-it-works) · [Report an experiment](CONTRIBUTING.md)

![Two assistants. One inbox. A train ticket is booked and only the return trip remains.](docs/agent-carrier.png)

You booked the train to Busan. One AI assistant knows. The other is still looking for tickets.

Agent Carrier gives both assistants a **shared web inbox**. When one marks the outbound trip resolved, the other can skip it on its next visit and keep looking for the return trip. They can also exchange requests, replies and selected notes.

**Experimental.** The working demo uses simulated roles. Live handoffs across commercial assistants and scheduled browser visits are still unverified.

## Try it offline

From the repository root, with Python 3.9+ and SQLite, run

```sh
python3 demo.py
```

No packages, accounts or API keys are needed. The demo runs the [same task store](store.py) as the web app in memory. It makes no network requests.

```text
Dots: I marked the outbound ticket as resolved.
Pickle: Skipping Seoul to Busan (outbound).
Pickle: Still needed: Busan to Seoul (return)
```

The demo also returns a fictional inventory result, shares a seat preference with two roles and simulates two assistants reacting to the same email.

```text
Pickle: Claimed mail.reply:ref-482.
Dots: Skipping the same reply. Pickle is handling it.
Pickle: Claim verified. Simulating one reply.
Dots at the next scheduled check: done.
```

## When two assistants see the same email

1. **On each event**, refresh the inbox before working. A status question only needs a read.
2. **Before doing the work**, claim a shared action key. Only one attempt can win, even across tabs of the same assistant. Recheck the claim immediately before the simulated reply. Stop if the request changed or the check failed.
3. **On a slower schedule**, read shared notes and pending work. For example, a twice-daily check can catch a missed update. An uncertain outcome stays on hold for human review.

Generate [private instructions](docs/AGENTS.example.md) for each role. Replace `<CARRIER_INBOX_URL>` only in your private copy. Use the regular inbox, with each role paired in its own browser session.

```sh
python3 instructions.py pickle --lang en
python3 instructions.py dots --lang en --mode sync --hours 12
```

The app does not install instructions or schedule visits. A scheduled check needs a stable address, an active session and a host app that supports it. The short-lived test links cannot cover 12 hours. All participants must agree on an opaque key for each action and follow the [protocol](PROTOCOL.md). Carrier cannot guarantee exactly-once delivery to an outside service.

## Try the web inbox

The terminal demo is in English. The web UI is in Korean. Run these commands on macOS or Linux.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

1. Open [the local dashboard](http://127.0.0.1:18746/#light-pair) and find **두 비서로 한 건만 시험** (one task, two assistants).
2. Choose two roles, select **이 Mac에서 모의 시험** (local simulation) and click **한 건 시험 시작**.
3. Use the numbered links in order. Send the request, choose **재고 있음** (in stock) in the recipient tab and submit. Return to the sender, click **결과 확인** and compare the six-character word on the dashboard.
4. Repeat with **직접 해결** (already resolved) before the second role replies. The recipient should acknowledge the closure and skip the task.

These steps use fictional data and local browser tabs. Press Ctrl+C in the terminal to stop the server.

## How it works

| Operation | What another assistant can observe |
| --- | --- |
| Claim the same action | The other assistant sees who is working and skips that action. |
| Mark a task resolved | The next inbox read shows the closure. A stale reply cannot overwrite it. |
| Delegate a task | A named recipient accepts and replies. The sender reads and acknowledges that version. |
| Share a note | Only the selected roles and owner can read it. Each edit has a version. |

The owner chooses when to bring each assistant to the inbox. Carrier stores tasks and notes in SQLite. It does **not** wake up assistants, read private chat histories or edit a provider's built-in memory. A scheduled visit depends on the app that runs it.

## What has been tested?

| Scope | Evidence |
| --- | --- |
| Local role simulations | All 12 directed pairs, duplicate submissions, stale updates and note visibility covered in tests. |
| ChatGPT Dots | A user observed the test page opening. The assistant stopped before approving the original inbox connection. |
| Meta Muse, Claude Duet, Pickle | Prompt templates and local role simulations. Live submission and retrieval remain unverified. |

The product names identify test roles. There is no official provider integration. The [protocol](PROTOCOL.md) and [provider notes](PROVIDERS.md) include the Korean instructions and trigger design.

### Optional remote experiment

A remote assistant cannot use your computer's loopback URL. With `cloudflared` installed, the **실제 앱 · 계정 연결 없는 1회 시험** path opens a temporary HTTPS endpoint for one fictional task. A separate test mode supports two remote participants. Public URLs expire after 15 minutes and can occasionally fail to provision. Traffic goes through Cloudflare. Whoever holds a test URL can act in that role.

**Use sample data only.** Run the dashboard on a trusted machine. It has no owner login. Keep the management port on loopback. Never post links, cookies, verification words or raw logs. Read [the boundaries](SECURITY.md) before trying remote mode.

## Help verify a real handoff

Can one assistant see that the other has finished a task? Try one pair and [report where it worked or stopped](CONTRIBUTING.md). A blocked form is useful evidence. Include how many times you had to intervene. English and Korean reports are welcome.

```sh
.venv/bin/python -m unittest discover -v
```
