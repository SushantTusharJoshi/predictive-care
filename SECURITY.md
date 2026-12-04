# Security

PredictiveCare is a portfolio demo on synthetic data. It holds no real patient data and is not a covered system.

## Reporting a problem

Please do not open a public issue. Use GitHub's private vulnerability reporting on this repository (Security tab,
"Report a vulnerability"), or contact the maintainer through GitHub.

## Audit of 2026-11-04 and status

| Finding | Status |
|---|---|
| Accounts with password equal to username could run in production | Fixed in [#11](https://github.com/SushantTusharJoshi/predictive-care/pull/11): off in production unless `DEMO_LOGINS=true`; real accounts are bcrypt hashes in `AUTH_USERS` |
| Five routes read patient data without an audit-log row | Fixed in [#12](https://github.com/SushantTusharJoshi/predictive-care/pull/12), with a static test that fails if a new PHI route forgets `log_audit` |
| `sort_by` reached `getattr` on the ORM model unchecked | Fixed in [#14](https://github.com/SushantTusharJoshi/predictive-care/pull/14): allowlist, 400 otherwise |
| Free-text `insurance_type` could reach an LLM prompt | Fixed in [#14](https://github.com/SushantTusharJoshi/predictive-care/pull/14): fixed list on create, mapped to that list before any prompt |
| Error bodies echoed exception text | Fixed in [#14](https://github.com/SushantTusharJoshi/predictive-care/pull/14): generic body, details logged server-side |
| CORS allowed any `*.vercel.app` origin with credentials | Fixed in [#14](https://github.com/SushantTusharJoshi/predictive-care/pull/14): only `FRONTEND_URL` |

## Hardening added in the same series

- Demo accounts were made view-only for actions in [#14](https://github.com/SushantTusharJoshi/predictive-care/pull/14).
  Since the role split (PC-R1) the demo runs on synthetic data with every demo account acting with its full role by
  default (`DEMO_FULL_ROLE`); the admin role never approves or overrides, and `DEMO_READ_ONLY=true` makes every
  demo account view-only again, which also withholds the audit log from the demo admin. The demo admin can never
  create or revoke staff invites ([#74](https://github.com/SushantTusharJoshi/predictive-care/pull/74)).
- Model pickles are loaded only when their sha256 matches the manifest ([#16](https://github.com/SushantTusharJoshi/predictive-care/pull/16)).
- LLM narratives pass a SHAP check and local rules, and Bedrock Guardrails when configured; otherwise the template is shown ([#18](https://github.com/SushantTusharJoshi/predictive-care/pull/18)).
- A least-privilege AWS policy template for the runtime ([#20](https://github.com/SushantTusharJoshi/predictive-care/pull/20)).

## Known open items

- The JWT is kept in `localStorage`, so an XSS bug would expose it. No SSO. Two-factor sign-in (TOTP) is required
  for real staff accounts: until one enrols, every staff route answers 403 (demo accounts and patients are exempt). Code attempts are limited in the
  database with a 24-hour lockout, and an admin can reset an account (see README "Two-factor sign-in").
- The narrative cache and caps are in-process, per worker. Rate limits are too by default; a Redis
  `RATE_LIMIT_STORAGE_URI` shares them (see the README's Rate limits section).
- No encryption at rest is configured by this repo; that is the database host's setting.
- The model hash check guards against corruption and swapped files, not against someone who can rewrite the
  manifest too. Signing the manifest would close that.
- The privacy controls are HIPAA-aligned design choices, not a compliance claim.

## Review of 2026-11-29

Findings, fixes and what was checked: [docs/security/review-2026-11-29.md](docs/security/review-2026-11-29.md).
Four medium findings fixed (login timing, proxy-keyed service limits, sign-up audit rows, raw paths in logs); low
findings documented with recommendations.
