# Demo email gate: what is kept and for how long

Update 2026-12-17 (owner decision): the sign-in page no longer asks for an email. The demo buttons and the public
`/demo` link sign in with the account name only, and nothing is stored. `POST /auth/demo-login` still accepts an
optional email with consent and keeps it as described below; rows from before the change are deleted by the same
90-day retention. The rest of this page describes that optional path.

The demo accounts on the sign-in page open only after the visitor enters an email address and ticks
"Send me follow-up about PredictiveCare. I can ask for deletion anytime." The page says: "We only use this email to
follow up about PredictiveCare and delete it after 90 days." Code: `backend/app/routers/demo_leads.py`,
`backend/app/data/models_demo_leads.py`, `frontend/app/SignInPage.tsx`. The demo data itself stays synthetic.

## What one demo sign-in stores

One row in `demo_leads`, written only when the consent box was ticked:

| Column | What it holds |
|---|---|
| `id` | Row number |
| `email` | The address as typed, trimmed and lower-cased |
| `consent` | Always true (no row is written without consent) |
| `consent_text_version` | Which wording of the consent text was shown (`CONSENT_TEXT_VERSION`, now `2026-11-30`) |
| `created_at` | When the visitor signed in (UTC) |
| `ip_hash` | HMAC-SHA256 of the client address, keyed with `DEMO_LEAD_IP_SALT` (else `JWT_SECRET`). The address itself is never stored |

The audit row of the sign-in (`audit_log`, action `login`) holds the demo account, its role, `method:
demo_email_form` and the consent text version. It never holds the email. Logs never print it either.

## Who can read it

`GET /admin/demo-leads` (admin role only; every other role gets 403, see `backend/tests/test_role_matrix.py`) returns
email, created_at and consent, newest first, 50 per page (at most 100). The demo admin login is public, so it gets
each address masked (`v***@example.com`); a real admin (an `AUTH_USERS` admin) sees it in full. Each read is audited
(`list_demo_leads`, page and count only).

## Retention

Rows older than 90 days are deleted:

- on every demo sign-in, right after the new row is written;
- on every `POST /ops/notify`, the scheduled job that already runs every 15 minutes (Railway cron `ops-notify`, with
  `.github/workflows/notify.yml` as the backup). The count deleted goes into that run's audit row
  (`demo_leads_deleted`). The daily `/ops/drift` check was not used: it is a read (GET) and answers 503 while no
  model is loaded.

A failed delete is logged and retried on the next call; it never blocks a sign-in.

## Deletion on request

There is no self-service delete yet. To honour a request, delete the rows for that address:
`DELETE FROM demo_leads WHERE email = lower('<address>');`

## Limits

10 demo sign-ins per minute per client address, and 20 per email per hour from any address. Past either, 429 with
the usual body.
