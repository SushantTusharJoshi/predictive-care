"""Claim reliability: how far a patient's own "I took my dose" answers can be trusted, and the adherence number
clinicians see once that trust is taken into account.

One update rule, `_apply_in_place`, runs over one event at a time in date order. A full replay of a patient's stored
history (backfill, or a backdated event) and the incremental update after a new claim, refill or ER encounter
both go through it, so they give the same state.

Events and what they say:
  claim   an adherence_events row with a YES or NO answer (or no answer field on older rows). Counts toward the
          claimed adherence. A YES on more days than the last refill could supply is evidence against the claims.
  refill  a pharmacy_refills row. Closes the period since the previous refill of the same medicine: if the patient
          claimed doses in it, every claimed day fitted the supply and no related ER visit fell in it, that is
          evidence for the claims. Also adds to the refill-based adherence (days covered by supply).
  er      an ER encounter whose complaint a medicine the patient said they were taking treats. Evidence against.

Reliability is a Beta(PRIOR_A + for, PRIOR_B + against) posterior with every piece of evidence decayed by
HALF_LIFE_DAYS, so recent behaviour counts most. Card: docs/cards/claim-reliability.md
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

from scipy.stats import beta as beta_dist
from sqlalchemy import text

from app.data.database_pg import get_session

# ---------- named constants, each with its reason (the only tuning knobs) ----------

# Uninformative prior: before any check, a claim is as likely true as false.
PRIOR_A = 1.0
PRIOR_B = 1.0
# Evidence loses half its weight every 180 days: two cycles of a 90-day supply, the longest in the data. A refill
# period is one check, so a patient on 90-day refills earns about four checks a year; a shorter half-life (60 days
# was tried) decays them faster than they arrive and such a patient could never reach Consistent, however honest.
HALF_LIFE_DAYS = 180
# An ER visit counts against a claim made in the 14 days before it: long enough to cover a missed week, short
# enough that the claim is about the same stretch of illness.
ER_LOOKBACK_DAYS = 14
# Share of the answers in that lookback that must be YES for the visit to contradict them: the patient said they
# were taking it most of the time (4 in 5 answers), so the visit is evidence against what they said.
ER_CLAIMED_SHARE = 0.8
# Claimed days may run this far past a refill's supply before the claims are called impossible: covers a
# few spare tablets, an early pickup or a refill logged a day late.
REFILL_GRACE_DAYS = 3
# Below this many checks (raw count, before decay) the patient has not been checked often enough to label.
MIN_EVIDENCE = 3
# The credible interval reported: 90 %, a 1-in-20 chance on each side.
INTERVAL = 0.90
# Labels compare the interval with a coin flip (0.5): above it at the low end means claims are true more often
# than not even when read pessimistically; below it at the high end, the opposite.
COIN_FLIP = 0.5
# Encounter types that are emergency visits in the data.
ER_TYPES = ("er", "emergency")
# Which ER complaints each medicine treats. The data has no indication column, so this table is the link
# between a visit and a medicine; a complaint not listed here never counts against a claim.
ER_TREATS = {
    "chest_pain": {"lisinopril", "atorvastatin", "amlodipine", "losartan", "metoprolol", "furosemide"},
    "shortness_of_breath": {"albuterol", "furosemide", "lisinopril", "losartan"},
}

RANK = {"refill": 0, "er": 1, "claim": 2}   # order inside one day: a refill opens the period its day belongs to


def event_key(ev: dict) -> list:
    return [ev["date"], RANK[ev["kind"]]]


def sort_events(events: list[dict]) -> list[dict]:
    return sorted(events, key=lambda e: (e["date"], RANK[e["kind"]], e.get("med") or "", str(e.get("taken")),
                                         e.get("complaint") or ""))


def new_state() -> dict:
    return {"key": None, "as_of": None, "a": 0.0, "b": 0.0, "n_for": 0, "n_against": 0,
            "claimed_taken": 0.0, "claimed_total": 0.0, "covered": 0.0, "span": 0.0,
            "n_claims": 0, "n_refills": 0, "meds": {}, "claim_meds": [], "refill_meds": [],
            "last_er": None, "last_against": None}


def _med(state: dict, name: str) -> dict:
    return state["meds"].setdefault(name, {"refill": None, "supply": None, "n_days": 0, "last_day": None,
                                           "recent": [], "er": False, "short": False})


def _add(lst: list, value: str) -> None:
    if value not in lst:
        lst.append(value)
        lst.sort()


def _advance(state: dict, d: str) -> None:
    """Decay every accumulated weight from the last event's date to this one."""
    if state["as_of"] and d > state["as_of"]:
        f = 0.5 ** ((date.fromisoformat(d) - date.fromisoformat(state["as_of"])).days / HALF_LIFE_DAYS)
        for k in ("a", "b", "claimed_taken", "claimed_total", "covered", "span"):
            state[k] *= f
    if not state["as_of"] or d > state["as_of"]:
        state["as_of"] = d


def _prune(m: dict, d: str) -> None:
    start = (date.fromisoformat(d) - timedelta(days=ER_LOOKBACK_DAYS)).isoformat()
    m["recent"] = [r for r in m["recent"] if r[0] >= start]


def apply_event(state: dict, ev: dict) -> dict:
    """The state after one event (a new dict; the input is not changed). Events must come in sort order."""
    return _apply_in_place(copy.deepcopy(state), ev)


# What it does: one event changes the state; replay and live updates both call only this.
# Catch it: "Replaying 5 years must give what live updates gave. How do you guarantee it?"
# Card: docs/cards/claim-reliability.md
def _apply_in_place(s: dict, ev: dict) -> dict:
    """The update rule: changes `s` for one event and returns it."""
    d = ev["date"]
    # STEP: decay what is already known to this event's date
    _advance(s, d)
    kind = ev["kind"]
    # DECISION: a claim adds to claimed adherence and may outrun the last refill's supply
    if kind == "claim":
        m = _med(s, ev["med"])
        _add(s["claim_meds"], ev["med"])
        s["claimed_total"] += 1
        s["n_claims"] += 1
        _prune(m, d)
        m["recent"].append([d, bool(ev["taken"])])
        m["recent"].sort()
        if ev["taken"]:
            s["claimed_taken"] += 1
            if m["last_day"] != d:
                m["n_days"] += 1
                m["last_day"] = d
            if m["refill"] and not m["short"] and m["n_days"] > m["supply"] + REFILL_GRACE_DAYS:
                m["short"] = True
                s["b"] += 1
                s["n_against"] += 1
                s["last_against"] = {"kind": "refill_short", "date": d, "med": ev["med"],
                                     "claimed_days": m["n_days"], "supply_days": m["supply"]}
    # DECISION: a refill closes the period since the last one: covered days, and evidence for clean claims
    elif kind == "refill":
        m = _med(s, ev["med"])
        _add(s["refill_meds"], ev["med"])
        s["n_refills"] += 1
        if m["refill"]:
            gap = (date.fromisoformat(d) - date.fromisoformat(m["refill"])).days
            if gap > 0:
                s["covered"] += min(m["supply"], gap)
                s["span"] += gap
            if m["n_days"] > 0 and not m["short"] and not m["er"]:
                s["a"] += 1
                s["n_for"] += 1
        m.update(refill=d, supply=int(ev.get("supply_days") or 30), n_days=0, last_day=None, er=False, short=False)
    # DECISION: an ER visit for a complaint a medicine the patient said they took treats is evidence against
    elif kind == "er":
        start = (date.fromisoformat(d) - timedelta(days=ER_LOOKBACK_DAYS)).isoformat()
        related = []
        for name in sorted(ER_TREATS.get(ev.get("complaint") or "", ())):
            m = s["meds"].get(name)
            if not m:
                continue
            answers = [t for (day, t) in m["recent"] if start <= day < d]
            if answers and sum(answers) / len(answers) >= ER_CLAIMED_SHARE:
                related.append(name)
        if related:
            for name in related:
                s["meds"][name]["er"] = True
            s["b"] += 1
            s["n_against"] += 1
            s["last_er"] = {"date": d, "complaint": ev.get("complaint"), "meds": related}
            s["last_against"] = {"kind": "er", **s["last_er"]}
    # RETURN: the new state, keyed by the last event applied
    s["key"] = event_key(ev)
    return s


def replay(events: list[dict], state: dict | None = None) -> dict:
    """apply_event over every event in order; one copy up front instead of one per event (11 M events on staging)."""
    s = copy.deepcopy(state) if state else new_state()
    for ev in sort_events(events):
        _apply_in_place(s, ev)
    return s


def can_apply(state: dict, ev: dict) -> bool:
    """A new event can be applied on top of the state only if it sorts at or after the last one applied."""
    return state["key"] is None or event_key(ev) >= state["key"]


def _pct(num: float, den: float):
    return round(100 * num / den, 1) if den > 1e-9 else None


def summarize(state: dict) -> dict:
    """What clinicians see: reliability, interval, labels, claimed vs refill vs effective adherence, and why."""
    a, b = PRIOR_A + state["a"], PRIOR_B + state["b"]
    tail = (1 - INTERVAL) / 2
    lo, hi = float(beta_dist.ppf(tail, a, b)), float(beta_dist.ppf(1 - tail, a, b))
    n = state["n_for"] + state["n_against"]
    claimed = _pct(state["claimed_taken"], state["claimed_total"])
    refill = _pct(state["covered"], state["span"])
    if n < MIN_EVIDENCE:
        label = "not_enough_data"
    elif lo >= COIN_FLIP:
        label = "consistent"
    elif hi <= COIN_FLIP:
        label = "inconsistent"
    elif state["n_for"] and state["n_against"]:
        label = "mixed"
    else:
        label = "not_enough_data"
    # the weight on the patient's own answers is the pessimistic end of the interval: little or mixed evidence
    # leaves the refill-based number in charge, long consistent evidence hands most of the weight to the claims
    weight = lo
    if claimed is not None and refill is not None:
        effective = round(weight * claimed + (1 - weight) * refill, 1)
    else:
        effective = refill
    return {
        "label": label,
        "not_enough_data": label == "not_enough_data",
        "mixed": label == "mixed",
        "reliability": round(a / (a + b), 3),
        "interval": [round(lo, 3), round(hi, 3)],
        "interval_width": round(hi - lo, 3),
        "checks": n, "checks_confirmed": state["n_for"], "checks_contradicted": state["n_against"],
        "claim_weight": round(weight, 3),
        "claimed_adherence_pct": claimed,
        "refill_adherence_pct": refill,
        "effective_adherence_pct": effective,
        "missing": _missing(state, n) if label == "not_enough_data" else [],
        "er_reason": _er_reason(state),
        "as_of": state["as_of"],
    }


def _missing(state: dict, n: int) -> list[str]:
    out = []
    if not state["n_claims"]:
        out.append("No dose answers from the patient yet.")
    if not state["n_refills"]:
        out.append("No pharmacy refills on record yet, so dose answers cannot be checked against supply.")
    elif state["n_claims"] and not set(state["claim_meds"]) & set(state["refill_meds"]):
        out.append("Refills on record are for different medicines than the ones the patient answers about.")
    if n < MIN_EVIDENCE:
        out.append(f"{n} of the {MIN_EVIDENCE} checks needed so far (a check is a refill period with dose answers,"
                   " or an ER visit after doses reported taken).")
    elif not out:
        out.append("The checks so far all point one way but are too few or too old to be sure.")
    return out


def _er_reason(state: dict):
    er = state["last_er"]
    if not er:
        return None
    meds = ", ".join(er["meds"])
    complaint = (er["complaint"] or "").replace("_", " ")
    return f"ER visit on {er['date']} ({complaint}) after {meds} was reported taken."


# ---------- the database side ----------

CLAIMS_SQL = """
SELECT patient_id::text AS pid, event_date AS d, medication_name AS med, taken
FROM adherence_events
WHERE patient_id::text = ANY(:ids) AND medication_name IS NOT NULL
  AND (patient_response IS NULL OR patient_response IN ('YES', 'NO'))
"""
REFILLS_SQL = """
SELECT patient_id::text AS pid, refill_date AS d, medication_name AS med, supply_days
FROM pharmacy_refills
WHERE patient_id::text = ANY(:ids) AND medication_name IS NOT NULL
"""
ER_SQL = """
SELECT patient_id::text AS pid, encounter_date AS d, chief_complaint AS complaint
FROM encounters
WHERE patient_id::text = ANY(:ids) AND encounter_type = ANY(:er_types)
"""


async def load_events(session, ids: list[str]) -> dict[str, list[dict]]:
    """Every stored event of these patients, read only (no source row is changed)."""
    out: dict[str, list[dict]] = {pid: [] for pid in ids}
    for r in await session.execute(text(CLAIMS_SQL), {"ids": ids}):
        out[r.pid].append({"kind": "claim", "date": r.d.isoformat(), "med": r.med, "taken": bool(r.taken)})
    for r in await session.execute(text(REFILLS_SQL), {"ids": ids}):
        out[r.pid].append({"kind": "refill", "date": r.d.isoformat(), "med": r.med, "supply_days": r.supply_days})
    for r in await session.execute(text(ER_SQL), {"ids": ids, "er_types": list(ER_TYPES)}):
        out[r.pid].append({"kind": "er", "date": r.d.isoformat(), "complaint": r.complaint})
    return out


UPSERT_SQL = """
INSERT INTO claim_reliability_state (patient_id, state, updated_at) VALUES (CAST(:pid AS uuid), CAST(:state AS json), NOW())
ON CONFLICT (patient_id) DO UPDATE SET state = EXCLUDED.state, updated_at = NOW()
"""


async def save_state(session, pid: str, state: dict) -> None:
    import json
    await session.execute(text(UPSERT_SQL), {"pid": pid, "state": json.dumps(state)})


async def load_state(session, pid: str) -> dict | None:
    row = (await session.execute(text("SELECT state FROM claim_reliability_state WHERE patient_id = CAST(:pid AS uuid)"),
                                 {"pid": pid})).first()
    return row.state if row else None


async def rebuild(pid: str) -> dict:
    """Full replay of one patient's stored history, saved. The same as the backfill does for every patient."""
    async with get_session() as session:
        state = replay((await load_events(session, [pid]))[pid])
        await save_state(session, pid, state)
    return state


async def record_event(pid: str, ev: dict) -> dict:
    """Apply one new event (already stored in its source table) to the saved state, in the request that stored it.
    A backdated event, or a patient never replayed, gets a full replay instead, so the result always equals one."""
    async with get_session() as session:
        state = await load_state(session, pid)
        if state is None or not can_apply(state, ev):
            state = replay((await load_events(session, [pid]))[pid])
        else:
            state = apply_event(state, ev)
        await save_state(session, pid, state)
    return state


async def get_claim_reliability(pid: str) -> dict:
    """The clinician summary from the saved state; a patient with no saved state yet is replayed in memory."""
    async with get_session() as session:
        state = await load_state(session, pid)
        if state is None:
            state = replay((await load_events(session, [pid]))[pid])
    return summarize(state)
