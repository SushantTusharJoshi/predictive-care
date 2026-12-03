"""Calls the API's /ops endpoints from Railway cron services, so they do not depend on GitHub's scheduler.

    OPS_JOB=notify    POST /ops/notify (reminders that are due; each goes out once), then
                      POST /ops/alerts/evaluate (in-app care-team alerts, FR-3.3.4; idempotent). Each runs even
                      when the other fails; a 503 "Models not loaded" or a 429 from the sweep is logged as a skip
    OPS_JOB=monitor   GET /ops/drift; on `drift`, starts a retrain (trigger=drift) and waits for it
    OPS_JOB=retrain   POST /ops/retrain?trigger=schedule and waits for the verified result

    needs: OPS_TOKEN (a reference to the API's OPS_TOKEN), API_BASE (https://..., no trailing path)
    alerts: BREVO_API_KEY, EMAIL_FROM (references to the API's), optional ALERT_EMAIL (default EMAIL_FROM)
The GitHub workflows notify.yml, monitor.yml and retrain.yml stay as a backup; every call is safe to repeat
(a 409 from /ops/retrain means a run is already going, and this job follows it). Exits non-zero on failure,
so the cron run shows as failed in Railway. On failure it also sends one email through the Brevo HTTPS API
(not through the API, which may be what failed) with the job, the time, the error and the last log lines; no email
on success. Prints counts and statuses only, never the token, the key or the addresses.
"""

import collections
import datetime
import json
import os
import sys
import time
import traceback
import urllib.error
import urllib.request

API = os.environ.get("API_BASE", "").rstrip("/")
TOKEN = os.environ.get("OPS_TOKEN", "")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"
LAST_LINES: collections.deque[str] = collections.deque(maxlen=8)  # what the alert email quotes


def log(line: str) -> None:
    print(line, flush=True)
    LAST_LINES.append(line)


def call(method: str, path: str, timeout: int = 300, retries: int = 3) -> tuple[int, dict]:
    """One request with the machine token; retries network errors and 5xx, returns (status, json body)."""
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(f"{API}{path}", method=method,
                                     headers={"Authorization": f"Bearer {TOKEN}", "User-Agent": "ops-cron"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == retries:
                body = e.read()[:300].decode(errors="replace")
                return e.code, {"detail": body}
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == retries:
                raise SystemExit(f"{method} {path} failed: {type(e).__name__}") from None
        log(f"{method} {path} attempt {attempt} failed; retrying")
        time.sleep(5 * attempt)
    raise AssertionError("unreachable")


def reminders() -> None:
    code, r = call("POST", "/ops/notify", timeout=120)
    if code != 200:
        raise SystemExit(f"POST /ops/notify returned {code}: {r.get('detail')}")
    keys = ("sent", "already_sent", "skipped_reserved", "skipped_preference", "failed", "sent_today", "cap",
            "cap_reached")
    log("notify " + " ".join(f"{k}={r.get(k)}" for k in keys))


def care_alerts() -> None:
    """The 15-minute care-team alert sweep. A 503 "Models not loaded" (nothing to score yet) and a 429 (the token's
    5/minute shared with notify.yml, so another caller just ran this idempotent sweep) are skips, not failures."""
    code, r = call("POST", "/ops/alerts/evaluate", timeout=100, retries=1)
    if code >= 500 and "Models not loaded" not in str(r.get("detail")):  # e.g. the proxy during a redeploy: once more
        log("POST /ops/alerts/evaluate attempt 1 failed; retrying")
        time.sleep(5)
        code, r = call("POST", "/ops/alerts/evaluate", timeout=100, retries=1)
    if code == 503 and "Models not loaded" in str(r.get("detail")):
        log("alerts skipped: models not loaded")
        return
    if code == 429:
        log("alerts skipped: rate limited (the sweep just ran from another caller)")
        return
    if code != 200:
        raise SystemExit(f"POST /ops/alerts/evaluate returned {code}: {r.get('detail')}")
    log("alerts " + " ".join(f"{k}={r.get(k)}" for k in ("assessed", "level_changes", "first_seen", "created"))
        + f" by_kind={json.dumps(r.get('by_kind') or {}, sort_keys=True)}")


def notify() -> None:
    """Reminders, then the alert sweep; one failing does not stop the other, and either failing fails the job."""
    errors = []
    for step in (reminders, care_alerts):
        try:
            step()
        except SystemExit as e:
            if e.code not in (None, 0):
                errors.append(e.code if isinstance(e.code, str) else f"{step.__name__} exit code {e.code}")
        except Exception as e:  # a dropped connection or a non-JSON body must not skip the other step
            traceback.print_exc()
            errors.append(f"{step.__name__}: {type(e).__name__} (unexpected)")
    if errors:
        raise SystemExit("; ".join(errors))


def retrain(trigger: str) -> None:
    code, r = call("POST", f"/ops/retrain?trigger={trigger}", timeout=60)
    if code == 202:
        log(f"retrain started run_id={r.get('run_id')} trigger={trigger}")
    elif code == 409:
        log("retrain already running; following it")
    else:
        raise SystemExit(f"POST /ops/retrain returned {code}: {r.get('detail')}")
    deadline = time.time() + 90 * 60
    while True:
        code, s = call("GET", "/ops/retrain", timeout=60)
        if code == 200 and s.get("state") != "running":
            break
        if time.time() >= deadline:
            raise SystemExit("retrain still running after 90 minutes")
        time.sleep(30)
    log("retrain " + " ".join(f"{k}={s.get(k)}" for k in ("run_id", "trigger", "state", "previous_version",
                                                          "new_version", "verified", "swapped", "error")))
    if s["state"] != "succeeded" or s.get("verified") is not True:
        raise SystemExit("retrain did not succeed with a verified model")


def monitor() -> None:
    code, r = call("GET", "/ops/drift")
    if code != 200:
        raise SystemExit(f"GET /ops/drift returned {code}: {r.get('detail')}")
    items = {**r.get("features", {}), **{f"score:{t}": v for t, v in r.get("scores", {}).items()}}
    drifting = sorted(name for name, v in items.items() if v.get("status") == "drift")
    s = r.get("storage") or {}
    storage = f"{s.get('status')} {s.get('percent')}%" if s else f"unknown ({r.get('storage_reason')})"
    log(f"drift status={r.get('status')} model={r.get('model_version')} n_live={r.get('n_live')} "
        f"drifting={','.join(drifting) or '-'} storage={storage}")
    if r.get("status") == "drift":
        retrain("drift")


def send_alert(job: str, error: str) -> bool:
    """One email through Brevo's HTTPS API. True when Brevo accepted it; never prints the key or the addresses."""
    key, sender = os.environ.get("BREVO_API_KEY", ""), os.environ.get("EMAIL_FROM", "")
    if not key or not sender:
        print("alert not sent: BREVO_API_KEY or EMAIL_FROM is not set", flush=True)
        return False
    service = os.environ.get("RAILWAY_SERVICE_NAME") or f"ops-{job}"
    where = " ".join(filter(None, (os.environ.get("RAILWAY_PROJECT_NAME"), os.environ.get("RAILWAY_ENVIRONMENT_NAME"))))
    when = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    text = (f"Job: {service} (OPS_JOB={job}){f', Railway {where}' if where else ''}\n"
            f"When: {when}\n"
            f"Error: {error}\n\n"
            "Last log lines:\n" + ("\n".join(LAST_LINES) or "(none)") + "\n\n"
            f"Full log: railway logs -s {service} -e {os.environ.get('RAILWAY_ENVIRONMENT_NAME') or 'production'}\n")
    body = {"sender": {"name": "PredictiveCare ops", "email": sender},
            "to": [{"email": os.environ.get("ALERT_EMAIL") or sender}],
            "subject": f"[PredictiveCare] {service} failed", "textContent": text}
    req = urllib.request.Request(BREVO_URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"api-key": key, "content-type": "application/json",
                                          "accept": "application/json", "User-Agent": "ops-cron"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status = r.status
    except urllib.error.HTTPError as e:
        status = e.code
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"alert send failed: {type(e).__name__}", flush=True)
        return False
    ok = 200 <= status < 300
    print(f"alert sent status={status}" if ok else f"alert send failed: HTTP {status}", flush=True)
    return ok


def main() -> int:
    """Runs the job; on any failure prints the error, sends the alert and returns 1 (whether or not it was sent)."""
    job = os.environ.get("OPS_JOB", "")
    jobs = {"notify": notify, "monitor": monitor, "retrain": lambda: retrain("schedule")}
    try:
        if job not in jobs:
            raise SystemExit(f"OPS_JOB must be one of {', '.join(jobs)}")
        missing = [k for k in ("API_BASE", "OPS_TOKEN") if not os.environ.get(k)]
        if missing:
            raise SystemExit(f"not set: {', '.join(missing)}")
        jobs[job]()
        return 0
    except SystemExit as e:
        if e.code in (None, 0):
            return 0
        error = e.code if isinstance(e.code, str) else f"exit code {e.code}"
    except Exception as e:  # anything unexpected still alerts; the email gets the class only, the log the traceback
        traceback.print_exc()
        error = f"{type(e).__name__} (unexpected)"
    print(error, file=sys.stderr, flush=True)
    send_alert(job or "unset", error[:500])
    return 1


if __name__ == "__main__":
    sys.exit(main())
