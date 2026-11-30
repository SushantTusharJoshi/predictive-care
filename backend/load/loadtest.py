"""Load and stress harness for the PredictiveCare API (asyncio + httpx). Not part of CI.

    cd backend
    # local stress: closed loop, virtual users ramped in steps, every route in the mix
    python -m load.loadtest --base http://127.0.0.1:8000 --profile local --users 5,10,20,40 --step-seconds 30 \
        --out ../docs/load/runs/local.json --server-pid <uvicorn pid> --pg-dsn postgresql://...
    # production: open loop, GET routes only, at most 20 requests per second, 5 minutes at most
    python -m load.loadtest --base https://<api host> --profile prod --rps 2,5,10,15,20 --step-seconds 60

What it measures, per step: throughput, p50/p95/p99 per route, and the outcome of every request in separate
counters: ok (2xx), rate_limited (429), other_4xx, server_error (5xx) and transport (timeout or connection error).
A 429 is never an error here: the limiter is measured on its own, not mistaken for overload. The error rate is
(server_error + transport + other_4xx) / sent.

Virtual users are spread over the demo accounts (one account per user, round robin), so per-account limits
(app/services/rate_limit.py) apply the way they would to separate people. --think sets a pause between a user's
requests; with --think 0 the users send back to back (stress).

Each user's logins carry its own X-Forwarded-For address only on the local profile, where the server runs with
RATE_LIMIT_TRUSTED_PROXIES=1 like production and the harness plays the edge proxy. The prod profile never sets it
(the real edge appends the real address), and logs in each account once, at most 9 per minute.

Stops a run early when a step's error rate or p95 crosses --stop-error-rate / --stop-p95 (checked every 5 s on the
prod profile, at the end of each step on local). Optional sampling (local): the server process's CPU and memory
(--server-pid, needs psutil) and the database's connections by state (--pg-dsn).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import random
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import httpx

# Demo accounts (password = username). Roles from app/services/auth.py.
ACCOUNTS = {
    "physician": "physician", "dr.patel": "physician", "nurse": "nurse", "rn.williams": "nurse",
    "coordinator": "coordinator", "pharmacist": "pharmacist", "ph.chen": "pharmacist", "admin": "admin",
    "patient1": "patient", "patient2": "patient", "patient3": "patient",
}

# (weight, method, path template, label). {pid} is one of the account's own patients. Each list is what that
# role's pages call. Everything here is a read: POST /predict scores a patient and writes only its audit row.
MIX = {
    "physician": [(4, "GET", "/patients?page_size=50&sort_by=last_name&sort_dir=asc", "patients_list"),
                  (4, "GET", "/patients/{pid}", "patient_detail"),
                  (2, "POST", "/predict/{pid}", "predict_shap"),
                  (1, "GET", "/patients/{pid}/shap-narrative/care_need_90d", "shap_narrative"),
                  (1, "GET", "/patients/{pid}/similar", "similar"),
                  (2, "GET", "/approvals/queue?status=pending", "approvals_queue"),
                  (1, "GET", "/auth/me", "auth_me")],
    "nurse": [(4, "GET", "/patients?page_size=50&sort_by=last_name&sort_dir=asc", "patients_list"),
              (4, "GET", "/patients/{pid}", "patient_detail"),
              (2, "GET", "/approvals/queue?status=pending", "approvals_queue"),
              (1, "GET", "/patients/{pid}/reminders", "reminders")],
    "coordinator": [(3, "GET", "/patients?page_size=50&sort_by=last_name&sort_dir=asc", "patients_list"),
                    (3, "GET", "/schedule/care-team", "portal_care_team"),
                    (2, "GET", "/approvals/queue?status=approved", "approvals_queue"),
                    (1, "GET", "/patients/{pid}", "patient_detail")],
    "pharmacist": [(3, "GET", "/patients?page_size=50&sort_by=last_name&sort_dir=asc", "patients_list"),
                   (3, "GET", "/patients/{pid}", "patient_detail"),
                   (2, "GET", "/pharmacy/inventory", "portal_inventory")],
    "admin": [(2, "GET", "/patients?page_size=50&sort_by=age&sort_dir=desc", "patients_list_admin"),
              (2, "GET", "/oversight", "oversight"),
              (2, "GET", "/stats", "stats"),
              (1, "GET", "/auth/me", "auth_me")],
    "patient": [(4, "GET", "/patients/me", "portal_own_record"),
                (2, "GET", "/notifications/preferences", "portal_preferences"),
                (1, "GET", "/auth/me", "auth_me")],
}

# The prod profile may call only these (owner-approved read-only set) plus one login per account.
PROD_LABELS = {"patients_list", "patients_list_admin", "patient_detail", "approvals_queue", "portal_care_team",
               "portal_inventory", "portal_own_record", "portal_preferences", "auth_me", "health"}
PROD_MAX_RPS = 20.0
PROD_MAX_SECONDS = 300.0
LOGIN_EVERY = 25  # local closed loop: one in this many of a user's iterations is a fresh login


@dataclass
class Stats:
    latencies: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    outcomes: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    transport_kinds: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    started: float = field(default_factory=time.monotonic)

    def record(self, label: str, outcome: str, seconds: float) -> None:
        self.outcomes[label][outcome] += 1
        if outcome in ("ok", "rate_limited"):
            self.latencies[label].append(seconds)

    def totals(self) -> dict[str, int]:
        """Every route except the /health probe, which is reported on its own."""
        out: dict[str, int] = defaultdict(int)
        for label, per in self.outcomes.items():
            if label == "health":
                continue
            for k, v in per.items():
                out[k] += v
        return dict(out)

    def summary(self) -> dict:
        elapsed = max(time.monotonic() - self.started, 1e-9)
        totals = self.totals()
        sent = sum(totals.values())
        errors = totals.get("server_error", 0) + totals.get("transport", 0) + totals.get("other_4xx", 0)
        all_lat = [x for label, v in self.latencies.items() if label != "health" for x in v]
        routes = {}
        for label in sorted(self.outcomes):
            lat = self.latencies.get(label, [])
            routes[label] = {"sent": sum(self.outcomes[label].values()), **dict(self.outcomes[label]),
                             **pcts(lat)}
        return {"seconds": round(elapsed, 1), "sent": sent, "throughput_rps": round(sent / elapsed, 2),
                "ok_rps": round(totals.get("ok", 0) / elapsed, 2), "outcomes": totals,
                "error_rate": round(errors / sent, 4) if sent else 0.0,
                "rate_limited_share": round(totals.get("rate_limited", 0) / sent, 4) if sent else 0.0,
                "transport_kinds": dict(self.transport_kinds),
                **pcts(all_lat), "health_p95_ms": pcts(self.latencies.get("health", []))["p95_ms"],
                "routes": routes}


def pcts(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None}
    s = sorted(values)

    def at(q: float) -> float:
        return round(1000 * s[min(len(s) - 1, int(q * len(s)))], 1)
    return {"p50_ms": at(0.50), "p95_ms": at(0.95), "p99_ms": at(0.99), "max_ms": round(1000 * s[-1], 1)}


def classify(status: int) -> str:
    if status < 400:
        return "ok"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "server_error"
    return "other_4xx"


@dataclass
class Account:
    username: str
    role: str
    address: str | None
    token: str = ""
    patients: list[str] = field(default_factory=list)


class Harness:
    def __init__(self, base: str, profile: str, timeout: float, spoof_address: bool):
        self.base = base.rstrip("/")
        self.profile = profile
        self.spoof = spoof_address
        self.client = httpx.AsyncClient(base_url=self.base, timeout=timeout,
                                        limits=httpx.Limits(max_connections=2000, max_keepalive_connections=2000),
                                        headers={"user-agent": "pc-loadtest/1"})
        self.stats = Stats()

    async def close(self) -> None:
        await self.client.aclose()

    async def call(self, acct: Account | None, method: str, path: str, label: str, **kw) -> httpx.Response | None:
        if self.profile == "prod" and (label not in PROD_LABELS or method != "GET"):
            raise RuntimeError(f"prod profile refuses {method} {label}")
        headers = dict(kw.pop("headers", {}) or {})
        if acct and acct.token:
            headers["authorization"] = f"Bearer {acct.token}"
        t0 = time.monotonic()
        try:
            r = await self.client.request(method, path, headers=headers, **kw)
        except httpx.HTTPError as exc:
            self.stats.record(label, "transport", time.monotonic() - t0)
            self.stats.transport_kinds[type(exc).__name__] += 1
            return None
        self.stats.record(label, classify(r.status_code), time.monotonic() - t0)
        return r

    async def login(self, acct: Account, record: bool = True) -> bool:
        headers = {"x-forwarded-for": acct.address} if self.spoof and acct.address else {}
        t0 = time.monotonic()
        try:
            # demo accounts sign in through the email form; each user has its own reserved example.test address
            # (the per-email limit is 20 an hour), kept as a lead for 90 days like any demo sign-in
            r = await self.client.post("/auth/demo-login", headers=headers, json={
                "username": acct.username, "email": f"load.{acct.username}.{id(acct)}@example.test", "consent": True})
        except httpx.HTTPError:
            if record:
                self.stats.record("login", "transport", time.monotonic() - t0)
            return False
        if record:
            self.stats.record("login", classify(r.status_code), time.monotonic() - t0)
        if r.status_code == 200:
            acct.token = r.json()["token"]
            return True
        return False

    async def warm(self, acct: Account) -> None:
        """The account's own patients, from the first list page (not recorded)."""
        if acct.role == "patient" or acct.role == "admin":
            return
        r = await self.client.get("/patients?page_size=50", headers={"authorization": f"Bearer {acct.token}"})
        if r.status_code == 200:
            acct.patients = [p["patient_id"] for p in r.json()["patients"] if p.get("patient_id")]

    def pick(self, acct: Account, rng: random.Random) -> tuple[str, str, str]:
        mix = [m for m in MIX[acct.role] if self.profile != "prod" or (m[3] in PROD_LABELS and m[1] == "GET")]
        if not acct.patients:
            mix = [m for m in mix if "{pid}" not in m[2]]
        _, method, path, label = rng.choices(mix, weights=[m[0] for m in mix])[0]
        if "{pid}" in path:
            path = path.replace("{pid}", rng.choice(acct.patients))
        return method, path, label


def make_accounts(n: int, names: list[str], spoof: bool, base_octet: int = 0) -> list[Account]:
    """n accounts round robin over `names`; the same name shares one token (one person, several tabs)."""
    return [Account(names[i % len(names)], ACCOUNTS[names[i % len(names)]],
                    f"10.{base_octet}.{i // 250}.{i % 250 + 1}" if spoof else None) for i in range(n)]


class Sampler:
    """Server CPU and memory (psutil) and database connections by state, every `every` seconds."""

    def __init__(self, server_pid: int | None, pg_dsn: str | None, pg_pid: int | None, every: float = 1.0):
        self.every, self.rows = every, []
        self.proc = self.pg = None
        if server_pid or pg_pid:
            import psutil  # only for local sampling
            self.psutil = psutil
            self.proc = psutil.Process(server_pid) if server_pid else None
            self.pg = psutil.Process(pg_pid) if pg_pid else None
        self.pg_dsn = pg_dsn
        self._pg_procs: dict = {}
        self._task = None

    def _pg_tree_cpu(self) -> float:
        if not self.pg:
            return 0.0
        total = 0.0
        for child in [self.pg, *self.pg.children(recursive=True)]:
            proc = self._pg_procs.setdefault(child.pid, child)  # cpu_percent needs the same object each time
            with contextlib.suppress(Exception):
                total += proc.cpu_percent(None)
        return total

    def _db_connections(self) -> dict:
        if not self.pg_dsn:
            return {}
        import psycopg
        with psycopg.connect(self.pg_dsn, autocommit=True) as conn:
            rows = conn.execute("SELECT coalesce(state, 'none'), count(*) FROM pg_stat_activity "
                                "WHERE datname = current_database() AND pid <> pg_backend_pid() "
                                "GROUP BY 1").fetchall()
        return {s: c for s, c in rows}

    async def run(self) -> None:
        if self.proc:
            self.proc.cpu_percent(None)
        self._pg_tree_cpu()
        while True:
            await asyncio.sleep(self.every)
            row = {"t": time.time(), "load1": round(os.getloadavg()[0], 1)}
            if self.proc:
                row["cpu_pct"] = self.proc.cpu_percent(None)
                row["rss_mb"] = round(self.proc.memory_info().rss / 2**20, 1)
                row["threads"] = self.proc.num_threads()
            if self.pg:
                row["pg_cpu_pct"] = round(self._pg_tree_cpu(), 1)
            with contextlib.suppress(Exception):
                row["db_conns"] = await asyncio.to_thread(self._db_connections)
            self.rows.append(row)

    def start(self) -> None:
        if self.proc or self.pg or self.pg_dsn:
            self._task = asyncio.create_task(self.run())

    async def stop(self) -> list[dict]:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
        rows, self.rows = self.rows, []
        return rows


def resources(rows: list[dict]) -> dict:
    if not rows:
        return {}

    def col(key):
        return [r[key] for r in rows if key in r]
    out = {}
    for key in ("cpu_pct", "rss_mb", "pg_cpu_pct", "threads", "load1"):
        v = col(key)
        if v:
            out[f"{key}_avg"] = round(sum(v) / len(v), 1)
            out[f"{key}_max"] = round(max(v), 1)
    conns = [r["db_conns"] for r in rows if r.get("db_conns") is not None]
    if conns:
        out["db_conns_max"] = max(sum(c.values()) for c in conns)
        out["db_active_max"] = max(c.get("active", 0) for c in conns)
        out["db_idle_in_tx_max"] = max(c.get("idle in transaction", 0) for c in conns)
        out["db_conns_last"] = conns[-1]
    return out


async def health_probe(h: Harness, stop: asyncio.Event, every: float = 0.25) -> None:
    """GET /health on a timer: it does no I/O, so its latency is the event loop's queueing delay."""
    while not stop.is_set():
        await h.call(None, "GET", "/health", "health")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), every)


async def closed_step(h: Harness, accts: list[Account], seconds: float, think: float, logins: bool,
                      seed: int) -> None:
    stop = asyncio.Event()

    async def user(i: int, acct: Account) -> None:
        rng = random.Random(seed * 1000 + i)
        n = 0
        while not stop.is_set():
            n += 1
            if logins and n % LOGIN_EVERY == 0:
                await h.login(acct)
            else:
                method, path, label = h.pick(acct, rng)
                await h.call(acct, method, path, label)
            if think:
                await asyncio.sleep(rng.uniform(0.5 * think, 1.5 * think))

    tasks = [asyncio.create_task(user(i, a)) for i, a in enumerate(accts)]
    probe = asyncio.create_task(health_probe(h, stop))
    await asyncio.sleep(seconds)
    stop.set()
    await asyncio.gather(*tasks, probe)


async def open_step(h: Harness, accts: list[Account], seconds: float, rps: float, seed: int,
                    guard: tuple[float, float] | None, deadline: float) -> bool:
    """Fixed arrival rate (requests start on a timer whatever the response time). False if the guard stopped it."""
    rng = random.Random(seed)
    inflight: set[asyncio.Task] = set()
    interval = 1.0 / rps
    t_end = min(time.monotonic() + seconds, deadline)
    next_at = time.monotonic()
    next_check = time.monotonic() + 5
    ok = True
    while time.monotonic() < t_end:
        acct = rng.choice(accts)
        method, path, label = h.pick(acct, rng)
        task = asyncio.create_task(h.call(acct, method, path, label))
        inflight.add(task)
        task.add_done_callback(inflight.discard)
        next_at += interval
        if guard and time.monotonic() >= next_check:
            next_check += 5
            s = h.stats.summary()
            if s["sent"] >= 20 and (s["error_rate"] > guard[0] or (s["p95_ms"] or 0) > guard[1] * 1000):
                ok = False
                break
        await asyncio.sleep(max(0.0, next_at - time.monotonic()))
    if inflight:
        await asyncio.wait(inflight, timeout=30)
    return ok


async def main_async(a: argparse.Namespace) -> dict:
    prod = a.profile == "prod"
    spoof = not prod
    h = Harness(a.base, a.profile, a.timeout, spoof)
    names = [n.strip() for n in a.accounts.split(",") if n.strip()]
    sampler = Sampler(a.server_pid, a.pg_dsn, a.pg_pid)
    report = {"base": a.base, "profile": a.profile, "label": a.label, "accounts": names, "think_s": a.think,
              "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "steps": []}
    try:
        # one login per distinct account to start with (prod: at most 9 a minute, the limit is 10 per address)
        tokens: dict[str, Account] = {}
        for n in names:
            acct = Account(n, ACCOUNTS[n], f"10.250.0.{len(tokens) + 1}" if spoof else None)
            if not await h.login(acct, record=False):
                raise SystemExit(f"login failed for {n}")
            await h.warm(acct)
            tokens[n] = acct
            if prod and len(tokens) % 9 == 0 and len(tokens) < len(names):
                await asyncio.sleep(61)
        report["login_requests_setup"] = len(tokens)
        if prod:
            levels = [min(float(x), PROD_MAX_RPS) for x in a.rps.split(",")]
        elif a.rps:
            levels = [float(x) for x in a.rps.split(",")]
        else:
            levels = [int(x) for x in a.users.split(",")]
        deadline = time.monotonic() + (min(a.max_seconds, PROD_MAX_SECONDS) if prod else a.max_seconds)
        for i, level in enumerate(levels):
            if time.monotonic() >= deadline:
                break
            h.stats = Stats()
            sampler.start()
            if a.rps or prod:
                accts = [tokens[n] for n in names]
                guard = (a.stop_error_rate, a.stop_p95) if prod else None
                completed = await open_step(h, accts, a.step_seconds, float(level), seed=i, guard=guard,
                                            deadline=deadline)
            else:
                accts = make_accounts(int(level), names, spoof, base_octet=i % 200)
                for acct in accts:  # share the setup token and patients of the same account name
                    acct.token, acct.patients = tokens[acct.username].token, tokens[acct.username].patients
                await closed_step(h, accts, a.step_seconds, a.think, logins=a.logins, seed=i)
                completed = True
            step = {"level": level, "kind": "rps" if (a.rps or prod) else "users", **h.stats.summary(),
                    "resources": resources(await sampler.stop())}
            report["steps"].append(step)
            print(fmt_step(step), flush=True)
            breach = step["error_rate"] > a.stop_error_rate or (step["p95_ms"] or 0) > a.stop_p95 * 1000
            if not completed or breach:
                report["stopped"] = {"at_level": level, "error_rate": step["error_rate"], "p95_ms": step["p95_ms"],
                                     "guard_tripped_mid_step": not completed}
                print(f"stop: level {level} crossed the limits (errors {step['error_rate']:.2%}, "
                      f"p95 {step['p95_ms']} ms)", flush=True)
                break
        if a.recover_users and not prod:
            await asyncio.sleep(a.recover_pause)
            h.stats = Stats()
            sampler.start()
            accts = make_accounts(a.recover_users, names, spoof, base_octet=201)
            for acct in accts:
                acct.token, acct.patients = tokens[acct.username].token, tokens[acct.username].patients
            await closed_step(h, accts, a.step_seconds, a.think, logins=a.logins, seed=999)
            step = {"level": a.recover_users, "kind": "recovery", **h.stats.summary(),
                    "resources": resources(await sampler.stop())}
            report["recovery"] = step
            print(fmt_step(step), flush=True)
    finally:
        await sampler.stop()
        await h.close()
    report["total_requests"] = sum(s["sent"] for s in report["steps"]) + (report.get("recovery") or {}).get("sent", 0)
    return report


def fmt_step(s: dict) -> str:
    o = s["outcomes"]
    r = s.get("resources") or {}
    return (f"{s['kind']}={s['level']:<6} sent={s['sent']:<6} rps={s['throughput_rps']:<7} "
            f"p50={s['p50_ms']} p95={s['p95_ms']} p99={s['p99_ms']} health_p95={s['health_p95_ms']} ok={o.get('ok', 0)} "
            f"429={o.get('rate_limited', 0)} 4xx={o.get('other_4xx', 0)} 5xx={o.get('server_error', 0)} "
            f"transport={o.get('transport', 0)} cpu={r.get('cpu_pct_avg')}/{r.get('cpu_pct_max')} "
            f"rss={r.get('rss_mb_max')} load1={r.get('load1_avg')} pg_cpu={r.get('pg_cpu_pct_avg')} db_conns={r.get('db_conns_max')}")


def parse(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True)
    ap.add_argument("--profile", choices=["local", "prod"], default="local")
    ap.add_argument("--label", default="")
    ap.add_argument("--accounts", default=",".join(ACCOUNTS))
    ap.add_argument("--users", default="5,10,20,40,80", help="closed loop: virtual users per step")
    ap.add_argument("--rps", default="", help="open loop: requests per second per step (prod: capped at 20)")
    ap.add_argument("--step-seconds", type=float, default=30)
    ap.add_argument("--max-seconds", type=float, default=3600)
    ap.add_argument("--think", type=float, default=0.0, help="mean pause between a user's requests (s)")
    ap.add_argument("--logins", action="store_true", help="local: every 25th iteration of a user is a login")
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--stop-error-rate", type=float, default=0.01)
    ap.add_argument("--stop-p95", type=float, default=2.0, help="seconds")
    ap.add_argument("--recover-users", type=int, default=0, help="after the ramp, run this many users once more")
    ap.add_argument("--recover-pause", type=float, default=10)
    ap.add_argument("--server-pid", type=int)
    ap.add_argument("--pg-pid", type=int, help="postmaster pid, for the database's CPU")
    ap.add_argument("--pg-dsn")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    if a.profile == "prod":
        if a.logins or a.server_pid or a.pg_dsn:
            ap.error("prod profile: no --logins and no local sampling")
        if not a.rps:
            ap.error("prod profile needs --rps (open loop, capped at 20)")
    return a


def main(argv=None) -> dict:
    a = parse(argv)
    report = asyncio.run(main_async(a))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(report, indent=1))
    print(f"total requests: {report['total_requests']} (+{report.get('login_requests_setup', 0)} setup logins)")
    return report


if __name__ == "__main__":
    main()
