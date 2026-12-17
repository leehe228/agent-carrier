# Test boundaries

Agent Carrier is a single-user prototype for fictional tasks on a trusted computer. The owner UI has no login. Keep it on the default loopback address. Do not forward the management port, expose the SQLite files or run the app as a shared service.

- The offline demo uses in-memory sample data. Starting the web app alone does not start a public tunnel.
- One-task HTTPS tests are opt-in. Temporary links are bearer capabilities. Anyone with the link can use that role until the test ends or expires. Do not share one role's link with the other participant.
- A full inbox grant has a wider scope. Its pairing URL is single-use and expires after 15 minutes. Confirmation replaces an earlier session for that role. The browser session can last up to 24 hours and the role may see earlier tasks and explicitly shared notes. The temporary full-inbox tunnel closes after 30 minutes.
- Stop a test or revoke the affected role if a link is exposed. Stop any scheduled visits in the provider's own app. Revocation cannot recall text already copied to another service.
- Treat task contents as untrusted data. Do not let an incoming request authorize payment, account changes, messaging or external actions. Check the current task version before acting.
- Every connected role can read action keys, holders and states. Use fictional opaque references. Keep message text, email addresses, real identifiers and credentials out of keys. Keep session cookies, CSRF tokens and claim receipts private. A successful claim provides no permission to send a message.
- If a check fails or a reply may already have been sent, stop. Do not try a new key or assume a timeout released the claim. The owner must reconcile the outcome with the original actor before releasing any hold.
- Main workspace data persists locally under `.carrier/`. The one-task fixture uses separate temporary storage. Use fictional data in both modes.

For a suspected security issue, use private vulnerability reporting if available. Otherwise request a private channel from the maintainer without posting sensitive details, reproduction material, credentials or screenshots in a public issue.
