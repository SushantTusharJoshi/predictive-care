# Card: role check where demo accounts act with their role by default and one switch makes them view-only

Code: `require_role` in [backend/app/services/auth.py](../../backend/app/services/auth.py).
Settings: `DEMO_FULL_ROLE` (default: every demo account): demo accounts that keep their full role; `DEMO_READ_ONLY` (off by default) restricts every demo account. Both in [backend/app/config.py](../../backend/app/config.py).
Tests: `TestDemoAccounts` (switch on), `TestDemoFullRoleByDefault` (switch off), `TestRealAccountsKeepPermissions` in [backend/tests/test_security.py](../../backend/tests/test_security.py).

## The question

"Your public demo shares its logins. How do you make them view-only for actions without touching real accounts?"

## How to catch it in an interview

Listen for: RBAC, least privilege, demo mode, tenant. Role says what a person is; a separate flag removes actions
from shared demo accounts without changing what real users can do. The demo runs on synthetic data, so every demo
account acts with its full role by default (the admin role itself never approves or overrides), and
`DEMO_READ_ONLY=true` makes every demo account view-only for actions.

## Flowchart

```mermaid
flowchart TD
    A[STEP: verify JWT, read role and demo flag<br/>demo = demo account AND (DEMO_READ_ONLY OR not in DEMO_FULL_ROLE)] --> D{DECISION: role allowed here?}
    D -->|no| X[403]
    D -->|yes| P{DECISION: action permission held, given demo?}
    P -->|no| Y[403 view-only]
    P -->|yes| R[RETURN: user]
```

## Slips (what this change fixed)

- Before: the demo admin could approve recommendations. PC-R1 removed approve and override from the admin role;
  reading the audit log stays an admin permission, so the demo admin reads it unless `DEMO_READ_ONLY=true`.
- Tokens issued before the `demo` claim existed are still treated as demo while a restriction applies, because the
  user table is checked too.
- Earlier: only the demo admin acted (`DEMO_FULL_ROLE=admin`); superseded by PC-R1 below.
- PC-R1: the admin lost approve and override, so `DEMO_FULL_ROLE` now lists every demo account and caregivers act on
  their care teams. Which patients and fields each role sees is in [visibility.md](visibility.md).
  `_restricted(flag, username)` is applied in `authenticate`, `create_token` and `is_demo_user`, so the login response, the
  token and the server check agree; the frontend banner and disabled buttons read that same flag.
- Error bodies no longer list the allowed roles.

## Interviewer questions and how the code answers

| Question | Answer in the code |
|---|---|
| Can demo accounts act? | Those listed in `DEMO_FULL_ROLE` (default all). Others are marked demo by `_restricted`, so `DEMO_DENIED` applies. |
| Which actions are withheld? | With `DEMO_READ_ONLY` on (or for a demo account not in `DEMO_FULL_ROLE`), `DEMO_DENIED`: approve and create recommendations, override predictions, create patients, record responses, view audit, manage users, invite staff, flag decisions and refills, schedule visits. |
| Can a demo user forge `demo: false`? | Not without the JWT secret. By default every demo token carries `demo: false` anyway, because every demo account acts. When a restriction applies, the user table still marks the name as demo, so a forged claim does not help. |
| Real admins? | `AUTH_USERS` accounts have `demo: False` and keep every role permission. |

## Twists

- Per-tenant data scoping on top of roles.
- Short-lived tokens with refresh, so a revoked demo flag applies within minutes.
