"""Calls the API's /ops endpoints from Railway cron services, so they do not depend on GitHub's scheduler.

    OPS_JOB=notify    POST /ops/notify (reminders that are due; each goes out once)
    OPS_JOB=monitor   GET /ops/drift; on `drift`, starts a retrain (trigger=drift) and waits for it
    OPS_JOB=retrain   POST /ops/retrain?trigger=schedule and waits for the verified result

    needs: OPS_TOKEN (a reference to the API's OPS_TOKEN), API_BASE (https://..., no trailing path)
The GitHub workflows notify.yml, monitor.yml and retrain.yml stay as a backup; every call is safe to repeat
(a 409 from /ops/retrain means a run is already going, and this job follows it). Exits non-zero on failure,
so the cron run shows as failed in Railway. Prints counts and statuses only, never the token.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

API = os.environ["API_BASE"].rstrip("/")
TOKEN = os.environ["OPS_TOKEN"]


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
        print(f"{method} {path} attempt {attempt} failed; retrying", flush=True)
        time.sleep(5 * attempt)
    raise AssertionError("unreachable")


def notify() -> None:
    code, r = call("POST", "/ops/notify", timeout=120)
    if code != 200:
        raise SystemExit(f"POST /ops/notify returned {code}: {r.get('detail')}")
    keys = ("sent", "already_sent", "skipped_reserved", "skipped_preference", "failed", "sent_today", "cap",
            "cap_reached")
    print("notify " + " ".join(f"{k}={r.get(k)}" for k in keys), flush=True)


def retrain(trigger: str) -> None:
    code, r = call("POST", f"/ops/retrain?trigger={trigger}", timeout=60)
    if code == 202:
        print(f"retrain started run_id={r.get('run_id')} trigger={trigger}", flush=True)
    elif code == 409:
        print("retrain already running; following it", flush=True)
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
    print("retrain " + " ".join(f"{k}={s.get(k)}" for k in ("run_id", "trigger", "state", "previous_version",
                                                            "new_version", "verified", "swapped", "error")),
          flush=True)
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
    print(f"drift status={r.get('status')} model={r.get('model_version')} n_live={r.get('n_live')} "
          f"drifting={','.join(drifting) or '-'} storage={storage}",
          flush=True)
    if r.get("status") == "drift":
        retrain("drift")


if __name__ == "__main__":
    job = os.environ.get("OPS_JOB", "")
    jobs = {"notify": notify, "monitor": monitor, "retrain": lambda: retrain("schedule")}
    if job not in jobs:
        sys.exit(f"OPS_JOB must be one of {', '.join(jobs)}")
    jobs[job]()
