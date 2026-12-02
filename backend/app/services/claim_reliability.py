"""Claim reliability: how far a patient's own "I took my dose" answers can be trusted, and the adherence number
clinicians see once that trust is taken into account.

One update rule, `_apply_in_place`, runs over one event at a time in date order. A full replay of a patient's stored
history (backfill, or a backdated event) and the incremental update after a new claim, refill, ER visit or confirmed
prescription both go through it, so they give the same state.

Events and what they say (medicine names are normalized to one key per ingredient first, app/services/med_knowledge):
  diagnosis   a diagnoses row: the patient has this condition from its onset date.
  medication  a medications row (a confirmed prescription among them): the medicine is on the patient's list.
  claim       an adherence_events row with a YES or NO answer (or no answer field on older rows). Counts toward the
              claimed adherence. A YES on more days than the last refill could supply is evidence against.
  refill      a pharmacy_refills row. Closes the period since the previous refill of the same medicine: claimed
              days that fitted the supply, with no related ER visit, are evidence for (full weight). For a claimed
              medicine that has never been refilled, the refill of another medicine for the same condition is partial
              evidence (PARTIAL_REFILL_WEIGHT): on time supports the claims, a lapse while the claims said "taken"
              counts against them. Refills for unrelated medicines are not evidence.
  er          an ER visit whose reason relates to a condition this patient has, after "Taken" answers for a medicine
              that treats that condition: evidence against, full weight for a direct link (chest pain with coronary
              disease), ER_PARTIAL_WEIGHT for a risk-factor link (chest pain with high blood pressure).

Reliability is a Beta(PRIOR_A + for, PRIOR_B + against) posterior with every piece of evidence decayed by
HALF_LIFE_DAYS, so recent behaviour counts most. Card: docs/cards/claim-reliability.md
"""
from __future__ import annotations

import copy
import json
from datetime import date, timedelta

from scipy.stats import beta as beta_dist
from sqlalchemy import text

from app.data.database_pg import get_session
from app.services import med_knowledge as mk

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
# A risk-factor link (chest pain in a patient with high blood pressure) is weaker evidence than the condition's own
# emergency (chest pain with coronary disease): half weight.
ER_PARTIAL_WEIGHT = 0.5
# A refill of another medicine for the same condition shows the patient is treating that condition, not that they
# took this medicine: half weight. General pharmacy activity (an unrelated medicine) counts for nothing.
PARTIAL_REFILL_WEIGHT = 0.5
# Claimed days may run this far past a refill's supply before the claims are called impossible: covers a
# few spare tablets, an early pickup or a refill logged a day late. The same grace decides an on-time refill.
REFILL_GRACE_DAYS = 3
# Below this much evidence (weights summed before decay, a partial check counts half) the patient is not labelled.
MIN_EVIDENCE = 3
# The credible interval reported: 90 %, a 1-in-20 chance on each side.
INTERVAL = 0.90
# Labels compare the interval with a coin flip (0.5): above it at the low end means claims are true more often
# than not even when read pessimistically; below it at the high end, the opposite.
COIN_FLIP = 0.5
# Encounter types that are emergency visits in the data.
ER_TYPES = ("er", "emergency")

STATE_VERSION = 2   # a saved state of another version is replayed, never reused
UNKNOWN_DATE = "0001-01-01"   # a diagnosis or medication with no date is known from the start
# order inside one day: what the patient has, then a refill (it opens the period its day belongs to), then visits
RANK = {"diagnosis": 0, "medication": 0, "refill": 1, "er": 2, "claim": 3}


def event_key(ev: dict) -> list:
    return [ev["date"], RANK[ev["kind"]]]


def sort_events(events: list[dict]) -> list[dict]:
    return sorted(events, key=lambda e: (e["date"], RANK[e["kind"]], e.get("med") or "", str(e.get("taken")),
                                         e.get("complaint") or "", e.get("condition") or ""))


def new_state() -> dict:
    return {"version": STATE_VERSION, "key": None, "as_of": None, "a": 0.0, "b": 0.0,
            "n_for": 0.0, "n_against": 0.0, "n_partial": 0,
            "claimed_taken": 0.0, "claimed_total": 0.0, "covered": 0.0, "span": 0.0,
            "n_claims": 0, "n_refills": 0, "meds": {}, "conditions": {}, "claim_meds": [], "refill_meds": [],
            "last_er": None, "last_against": None}


def _med(state: dict, name: str) -> dict:
    return state["meds"].setdefault(name, {"refill": None, "supply": None, "n_days": 0, "last_day": None,
                                           "recent": [], "er": False, "short": False,
                                           "answers": 0, "taken": 0, "snap": {}})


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


def _evidence(s: dict, side: str, weight: float, partial: bool = False) -> None:
    s["a" if side == "for" else "b"] += weight
    s["n_" + side] += weight
    s["n_partial"] += int(partial)


def apply_event(state: dict, ev: dict, partial: bool = True) -> dict:
    """The state after one event (a new dict; the input is not changed). Events must come in sort order."""
    return _apply_in_place(copy.deepcopy(state), ev, partial)


def _partial_refill(s: dict, key: str, m: dict, d: str, gap: int, supply: int) -> None:
    """Partial evidence for claimed medicines that were never refilled and treat a condition this refill treats."""
    on_time = gap <= supply + REFILL_GRACE_DAYS
    support = lapse = False
    for other in sorted(s["meds"]):
        o = s["meds"][other]
        if other == key or o["refill"] is not None or not (mk.treats(other) & mk.treats(key)):
            continue
        answers, taken = (o["answers"] - m["snap"].get(other, [0, 0])[0], o["taken"] - m["snap"].get(other, [0, 0])[1])
        if answers <= 0:
            continue
        support = support or (on_time and taken > 0)
        lapse = lapse or (not on_time and taken / answers >= ER_CLAIMED_SHARE)
    if support:
        _evidence(s, "for", PARTIAL_REFILL_WEIGHT, partial=True)
    elif lapse:
        _evidence(s, "against", PARTIAL_REFILL_WEIGHT, partial=True)
        s["last_against"] = {"kind": "partial_refill_lapse", "date": d, "med": key, "gap": gap, "supply": supply}


def _er_check(s: dict, ev: dict, d: str) -> None:
    reason = mk.er_reason(ev.get("complaint"))
    start = (date.fromisoformat(d) - timedelta(days=ER_LOOKBACK_DAYS)).isoformat()
    best = None
    for cond, onset in sorted(s["conditions"].items()):
        link = mk.relation(reason, cond) if onset <= d else None
        if not link:
            continue
        for key in sorted(s["meds"]):
            if cond not in mk.treats(key):
                continue
            answers = [t for (day, t) in s["meds"][key]["recent"] if start <= day < d]
            if not answers or sum(answers) / len(answers) < ER_CLAIMED_SHARE:
                continue
            weight = 1.0 if link == "direct" else ER_PARTIAL_WEIGHT
            if best is None or weight > best["weight"]:
                best = {"date": d, "reason": reason, "condition": cond, "med": key, "link": link, "weight": weight,
                        "taken": sum(answers), "answers": len(answers)}
    if best:
        s["meds"][best["med"]]["er"] = True
        _evidence(s, "against", best["weight"], partial=best["link"] == "partial")
        s["last_er"] = best
        s["last_against"] = {"kind": "er", **best}


# What it does: one event changes the state; replay and live updates both call only this.
# Catch it: "Replaying 5 years must give what live updates gave. How do you guarantee it?"
# Card: docs/cards/claim-reliability.md
def _apply_in_place(s: dict, ev: dict, partial: bool = True) -> dict:
    """The update rule: changes `s` for one event and returns it. `partial` False leaves out the partial refill
    evidence, only so the backfill can report how much it moved the labels."""
    d = ev["date"]
    # STEP: decay what is already known to this event's date
    _advance(s, d)
    kind = ev["kind"]
    key = mk.normalize_med(ev.get("med")) if ev.get("med") else None
    # DECISION: what the patient has (a condition, a medicine on the list) is context for later checks
    if kind in ("diagnosis", "medication"):
        if kind == "medication":
            _med(s, key)
        elif cond := mk.normalize_condition(ev.get("condition")):
            s["conditions"].setdefault(cond, d)
    # DECISION: a claim adds to claimed adherence and may outrun the last refill's supply
    elif kind == "claim":
        m = _med(s, key)
        _add(s["claim_meds"], key)
        s["claimed_total"] += 1
        s["n_claims"] += 1
        m["answers"] += 1
        _prune(m, d)
        m["recent"].append([d, bool(ev["taken"])])
        m["recent"].sort()
        if ev["taken"]:
            s["claimed_taken"] += 1
            m["taken"] += 1
            if m["last_day"] != d:
                m["n_days"] += 1
                m["last_day"] = d
            if m["refill"] and not m["short"] and m["n_days"] > m["supply"] + REFILL_GRACE_DAYS:
                m["short"] = True
                _evidence(s, "against", 1.0)
                s["last_against"] = {"kind": "refill_short", "date": d, "med": key,
                                     "claimed_days": m["n_days"], "supply_days": m["supply"]}
    # DECISION: a refill closes the period since the last one: covered days, full and partial evidence
    elif kind == "refill":
        m = _med(s, key)
        _add(s["refill_meds"], key)
        s["n_refills"] += 1
        if m["refill"]:
            gap = (date.fromisoformat(d) - date.fromisoformat(m["refill"])).days
            if gap > 0:
                s["covered"] += min(m["supply"], gap)
                s["span"] += gap
                if partial:
                    _partial_refill(s, key, m, d, gap, m["supply"])
            if m["n_days"] > 0 and not m["short"] and not m["er"]:
                _evidence(s, "for", 1.0)
        m.update(refill=d, supply=int(ev.get("supply_days") or 30), n_days=0, last_day=None, er=False, short=False)
        m["snap"] = {o: [s["meds"][o]["answers"], s["meds"][o]["taken"]] for o in sorted(s["meds"])
                     if o != key and mk.treats(o) & mk.treats(key)}
    # DECISION: an ER visit linked to the patient's own condition, after "Taken" for a medicine that treats it
    elif kind == "er":
        _er_check(s, ev, d)
    # RETURN: the new state, keyed by the last event applied
    s["key"] = event_key(ev)
    return s


def replay(events: list[dict], state: dict | None = None, partial: bool = True) -> dict:
    """apply_event over every event in order; one copy up front instead of one per event (11 M events on staging)."""
    s = copy.deepcopy(state) if state else new_state()
    for ev in sort_events(events):
        _apply_in_place(s, ev, partial)
    return s


def can_apply(state: dict, ev: dict) -> bool:
    """A new event can be applied on top of the state only if it sorts at or after the last one applied."""
    return state.get("version") == STATE_VERSION and (state["key"] is None or event_key(ev) >= state["key"])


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
        "checks": round(n, 1), "checks_confirmed": round(state["n_for"], 1),
        "checks_contradicted": round(state["n_against"], 1), "checks_partial": state["n_partial"],
        "claim_weight": round(weight, 3),
        "claimed_adherence_pct": claimed,
        "refill_adherence_pct": refill,
        "effective_adherence_pct": effective,
        "missing": _missing(state, n) if label == "not_enough_data" else [],
        "er_reason": er_reason_text(state["last_er"]),
        "as_of": state["as_of"],
    }


def _names(keys) -> str:
    return ", ".join(sorted(keys)) or "none"


def _missing(state: dict, n: float) -> list[str]:
    out = []
    claim_meds, refill_meds = set(state["claim_meds"]), set(state["refill_meds"])
    if not state["n_claims"]:
        out.append("No dose answers from the patient yet.")
    if not state["n_refills"]:
        out.append("No pharmacy refills on record yet, so dose answers cannot be checked against supply.")
    elif state["n_claims"] and not claim_meds & refill_meds:
        related = any(mk.treats(c) & mk.treats(r) for c in claim_meds for r in refill_meds)
        out.append(f"Refills on record ({_names(refill_meds)}) are for different medicines than the ones the patient "
                   f"answers about ({_names(claim_meds)}); "
                   + ("refills for the same condition count only as partial checks." if related
                      else "none of them treats the same condition, so not even a partial check is possible."))
    if n < MIN_EVIDENCE:
        out.append(f"{n:g} of the {MIN_EVIDENCE} checks needed so far (a partial check counts half).")
    elif not out:
        out.append("The checks so far all point one way but are too few or too old to be sure.")
    return out


def er_reason_text(er: dict | None) -> str | None:
    """One or two plain sentences: which visit, which condition, which medicine, what the patient reported."""
    if not er or "condition" not in er:
        return None
    when = date.fromisoformat(er["date"]).strftime("%B %-d, %Y")
    cond, med = mk.condition_words(er["condition"]), er["med"]
    text_ = (f"On {when} the patient went to the ER with {mk.reason_words(er['reason'])}. They have {cond}, "
             f"which {med} treats, and had answered \"Taken\" to {er['taken']} of {er['answers']} {med} reminders "
             f"in the {ER_LOOKBACK_DAYS} days before.")
    if er["link"] == "partial":
        text_ += (f" {mk.reason_words(er['reason']).capitalize()} is only partly linked to {cond}, so the visit "
                  "counts at half weight.")
    return text_


# ---------- the database side ----------

CLAIMS_SQL = """
SELECT patient_id::text AS pid, event_date AS d, medication_name AS med,
       COALESCE(patient_response = 'YES', taken) AS taken   -- the claim: a low-trust Yes is still a Yes claim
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
DIAGNOSES_SQL = """
SELECT patient_id::text AS pid, onset_date AS d, condition
FROM diagnoses
WHERE patient_id::text = ANY(:ids) AND condition IS NOT NULL
"""
MEDICATIONS_SQL = """
SELECT patient_id::text AS pid, start_date AS d, medication_name AS med
FROM medications
WHERE patient_id::text = ANY(:ids) AND medication_name IS NOT NULL
"""


def _iso(d) -> str:
    return d.isoformat() if d else UNKNOWN_DATE


async def load_events(session, ids: list[str]) -> dict[str, list[dict]]:
    """Every stored event of these patients, read only (no source row is changed)."""
    out: dict[str, list[dict]] = {pid: [] for pid in ids}
    for r in await session.execute(text(CLAIMS_SQL), {"ids": ids}):
        out[r.pid].append({"kind": "claim", "date": r.d.isoformat(), "med": r.med, "taken": bool(r.taken)})
    for r in await session.execute(text(REFILLS_SQL), {"ids": ids}):
        out[r.pid].append({"kind": "refill", "date": r.d.isoformat(), "med": r.med, "supply_days": r.supply_days})
    for r in await session.execute(text(ER_SQL), {"ids": ids, "er_types": list(ER_TYPES)}):
        out[r.pid].append({"kind": "er", "date": r.d.isoformat(), "complaint": r.complaint})
    for r in await session.execute(text(DIAGNOSES_SQL), {"ids": ids}):
        out[r.pid].append({"kind": "diagnosis", "date": _iso(r.d), "condition": r.condition})
    for r in await session.execute(text(MEDICATIONS_SQL), {"ids": ids}):
        out[r.pid].append({"kind": "medication", "date": _iso(r.d), "med": r.med})
    return out


UPSERT_SQL = """
INSERT INTO claim_reliability_state (patient_id, state, updated_at)
VALUES (CAST(:pid AS uuid), CAST(:state AS json), NOW())
ON CONFLICT (patient_id) DO UPDATE SET state = EXCLUDED.state, updated_at = NOW()
"""


async def save_state(session, pid: str, state: dict) -> None:
    await session.execute(text(UPSERT_SQL), {"pid": pid, "state": json.dumps(state)})


async def load_state(session, pid: str) -> dict | None:
    """The saved state, or None when there is none or it was saved by another version of the rule."""
    row = (await session.execute(text("SELECT state FROM claim_reliability_state WHERE patient_id = CAST(:pid AS uuid)"),
                                 {"pid": pid})).first()
    return row.state if row and row.state.get("version") == STATE_VERSION else None


async def rebuild(pid: str) -> dict:
    """Full replay of one patient's stored history, saved. The same as the backfill does for every patient."""
    async with get_session() as session:
        state = replay((await load_events(session, [pid]))[pid])
        await save_state(session, pid, state)
    return state


async def _record(session, pid: str, ev: dict) -> dict:
    state = await load_state(session, pid)
    if state is None or not can_apply(state, ev):
        state = replay((await load_events(session, [pid]))[pid])
    else:
        state = apply_event(state, ev)
    await save_state(session, pid, state)
    return state


async def record_event(pid: str, ev: dict, session=None) -> dict:
    """Apply one new event (already stored in its source table) to the saved state, in the request that stored it.
    With `session`, inside the caller's transaction, so the source row and the state commit together. A backdated
    event, or a patient never replayed, gets a full replay instead, so the result always equals one."""
    if session is not None:
        return await _record(session, pid, ev)
    async with get_session() as own:
        return await _record(own, pid, ev)


async def get_claim_reliability(pid: str) -> dict:
    """The clinician summary from the saved state; a patient with no saved state yet is replayed in memory."""
    async with get_session() as session:
        state = await load_state(session, pid)
        if state is None:
            state = replay((await load_events(session, [pid]))[pid])
    return summarize(state)
