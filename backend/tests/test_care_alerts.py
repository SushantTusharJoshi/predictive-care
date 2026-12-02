"""Care-team alerts by severity (FR-3.3.4): the rules, the idempotent sweep, what each role sees, and the ops route.

The database is mocked: FakeAlertStore keeps the same rules as SqlAlertStore (a state change is conditional on the
stored level and seq, a dedupe_key is stored once). The real SQL is in tests/test_care_alerts_pg.py.
"""
from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.ml import artifacts, drift
from app.ml import train as tr
from app.routers import care_alerts as routes
from app.services import auth
from app.services import care_alerts as rules
from tests.conftest import auth_header, login

THRESHOLDS = {"er_visit_30d": 0.06, "care_need_30d": 0.07, "care_need_90d": 0.18}
CAL = {"er_visit_30d": True, "care_need_30d": True, "care_need_90d": True}
P1, P2, P3 = (f"00000000-0000-0000-0000-00000000000{i}" for i in (1, 2, 3))
TOKEN = "ops-test-token-0123456789"
ANCHOR = date(2026, 5, 20)   # the day after the data's latest encounter


class FakeAlertStore:
    def __init__(self, team=(P1, P2), doses=(), anchor=ANCHOR):
        self.team = set(team)
        self.state: dict[str, dict] = {}
        self.alerts: list[dict] = []
        self.doses = list(doses)
        self.anchor = anchor
        self.baselined: set[str] = set()
        self.seen: set[str] = set()
        self.listed: list[dict] = []
        self.ack_result = None

    def care_team_patients(self):
        return set(self.team)

    def states(self):
        return {k: dict(v) for k, v in self.state.items()}

    def _insert(self, pid, alert):
        if any(a["dedupe_key"] == alert["dedupe_key"] for a in self.alerts):
            return False
        self.alerts.append({"patient_id": pid, **alert})
        return True

    def apply_level(self, pid, previous, level, model_version, alert):
        current = self.state.get(pid)
        if (previous is None) != (current is None) or (previous and current != previous):
            return False
        seq = (previous["seq"] if previous else 0) + (1 if alert else 0)
        self.state[pid] = {"level": level, "seq": seq}
        if alert:
            self._insert(pid, alert)
        return True

    def data_anchor(self):
        return self.anchor

    def missed_runs(self, patient_ids):
        """The same rule as the SQL: every miss after the last dose taken, from the whole history."""
        runs = {}
        for key in sorted({(d["patient_id"], d["medication_name"]) for d in self.doses if d["patient_id"] in patient_ids}):
            events = [d for d in self.doses if (d["patient_id"], d["medication_name"]) == key]
            last_taken = max((d["event_date"] for d in events if d["taken"]), default=None)
            misses = [d["event_date"] for d in events if not d["taken"] and (last_taken is None or d["event_date"] > last_taken)]
            if misses:
                runs[key] = {"patient_id": key[0], "medication_name": key[1], "missed": len(misses),
                             "run_start": min(misses), "last_miss": max(misses)}
        return list(runs.values())

    def add_alert(self, pid, alert):
        if alert["dedupe_key"] in self.seen:
            return False
        return self._insert(pid, alert)

    def outreach_baselined(self):
        return set(self.baselined)

    def mark_baselined(self, patient_ids):
        self.baselined |= set(patient_ids)

    def mark_seen(self, pid, key):
        self.seen.add(key)

    async def list_for(self, **kwargs):
        self.list_args = kwargs
        return list(self.listed)

    async def acknowledge(self, alert_id, *, username, role):
        self.ack_args = (alert_id, username, role)
        return self.ack_result


def _assess(**scores):
    return rules.assess(scores, CAL, THRESHOLDS)


def _doses(pid, med, pattern, start=date(2026, 5, 1)):
    """One event per day, oldest first: 1 = taken, 0 = missed."""
    return [{"patient_id": pid, "medication_name": med, "event_date": start + timedelta(days=i), "taken": bool(t)}
            for i, t in enumerate(pattern)]


# ── the rules ─────────────────────────────────────────────────────────────────

class TestRules:
    def test_er_score_at_its_own_threshold_is_moderate_not_immediate(self):
        a = _assess(er_visit_30d=0.06, care_need_30d=0.01, care_need_90d=0.05)
        assert a.level == "moderate" and a.reasons[0]["rule"] == "er_threshold"
        assert _assess(er_visit_30d=0.7, care_need_30d=0.01, care_need_90d=0.05).level == "moderate"
        assert _assess(er_visit_30d=0.0599, care_need_30d=0.01, care_need_90d=0.05).level == "low"

    def test_er_probability_above_07_calibrated_is_high(self):
        a = _assess(er_visit_30d=0.71, care_need_30d=0.01, care_need_90d=0.05)
        assert a.level == "high" and a.reasons[0]["rule"] == "high_band"

    def test_er_threshold_applies_to_an_uncalibrated_score_but_only_as_moderate(self):
        assert rules.assess({"er_visit_30d": 0.9}, {"er_visit_30d": False}, THRESHOLDS).level == "moderate"

    def test_bands_on_calibrated_scores_only(self):
        assert _assess(er_visit_30d=0.01, care_need_90d=0.71).level == "high"
        assert _assess(er_visit_30d=0.01, care_need_90d=0.5).level == "moderate"
        assert _assess(er_visit_30d=0.01, care_need_90d=0.4).level == "low"
        assert rules.assess({"care_need_90d": 0.9}, {"care_need_90d": False}, THRESHOLDS).level == "low"

    @pytest.mark.parametrize("previous,level,due", [
        (None, "high", False), (None, "moderate", False), (None, "low", False), ("low", "low", False),
        ("high", "high", False), ("moderate", "high", True), ("high", "moderate", True), ("high", "low", True),
        ("moderate", "low", True), ("low", "moderate", True),
    ])
    def test_which_level_changes_alert(self, previous, level, due):
        assert rules.risk_alert_due(previous, level) is due

    def test_routing(self):
        assert rules.ROUTE == {"low": "coordinator", "moderate": "nurse", "high": "physician"}
        assert rules.OUTREACH_ROLE == "nurse"

    def test_outreach_needs_three_misses_with_a_recent_last_one(self):
        run = {"missed": 3, "run_start": date(2026, 5, 10), "last_miss": date(2026, 5, 13)}
        assert rules.outreach_due(run, date(2026, 5, 20))                       # 7 days before the anchor
        assert not rules.outreach_due(run, date(2026, 5, 21))                   # 8 days
        assert not rules.outreach_due({**run, "missed": 2}, date(2026, 5, 14))

    def test_high_risk_medication_names(self):
        assert rules.is_high_risk_medication("Lisinopril 10 MG Oral Tablet")
        assert rules.is_high_risk_medication("furosemide")
        assert not rules.is_high_risk_medication("omeprazole")
        assert not rules.is_high_risk_medication("")


# ── the sweep ─────────────────────────────────────────────────────────────────

class TestSweep:
    @staticmethod
    def _baseline(store, assessments):
        out = rules.sweep(store, assessments, "v1")
        assert out["created"] == []
        return out

    def test_a_first_sweep_over_many_patients_creates_no_alerts(self):
        team = [f"00000000-0000-0000-0000-{i:012d}" for i in range(1, 501)]
        store = FakeAlertStore(team=team)
        levels = [_assess(er_visit_30d=0.9), _assess(er_visit_30d=0.01, care_need_90d=0.5), _assess(er_visit_30d=0.01)]
        out = rules.sweep(store, {pid: levels[i % 3] for i, pid in enumerate(team)}, "v1")
        assert out["created"] == [] and store.alerts == [] and out["first_seen"] == 500
        assert out["levels"] == {"high": 167, "moderate": 167, "low": 166}
        assert all(st["seq"] == 0 for st in store.state.values())

    def test_a_real_level_change_after_the_first_sweep_creates_exactly_one(self):
        team = [f"00000000-0000-0000-0000-{i:012d}" for i in range(1, 201)]
        store = FakeAlertStore(team=team)
        low = {pid: _assess(er_visit_30d=0.01) for pid in team}
        self._baseline(store, low)
        out = rules.sweep(store, {**low, team[7]: _assess(er_visit_30d=0.9)}, "v1")
        assert [(a["patient_id"], a["severity"], a["route_role"]) for a in out["created"]] == \
            [(team[7], "high", "physician")]
        assert out["created"][0]["details"]["immediate"] is True and out["level_changes"] == 1

    def test_a_repeat_sweep_adds_nothing(self):
        store = FakeAlertStore()
        self._baseline(store, {P1: _assess(er_visit_30d=0.01), P2: _assess(er_visit_30d=0.01)})
        changed = {P1: _assess(er_visit_30d=0.9), P2: _assess(er_visit_30d=0.01, care_need_90d=0.5)}
        assert len(rules.sweep(store, changed, "v1")["created"]) == 2
        again = rules.sweep(store, changed, "v1")
        assert again["created"] == [] and again["level_changes"] == 0 and len(store.alerts) == 2

    def test_moderate_goes_to_the_nurse_and_a_drop_to_low_to_the_coordinator(self):
        store = FakeAlertStore()
        self._baseline(store, {P1: _assess(er_visit_30d=0.9)})
        rules.sweep(store, {P1: _assess(er_visit_30d=0.06)}, "v1")
        rules.sweep(store, {P1: _assess(er_visit_30d=0.01)}, "v1")
        assert [(a["severity"], a["route_role"]) for a in store.alerts] == [("moderate", "nurse"),
                                                                          ("low", "coordinator")]
        assert store.alerts[1]["details"]["from_level"] == "moderate"

    def test_back_up_again_is_a_new_event(self):
        store = FakeAlertStore()
        self._baseline(store, {P1: _assess(er_visit_30d=0.01)})
        for er in (0.9, 0.01, 0.9):
            rules.sweep(store, {P1: _assess(er_visit_30d=er)}, "v1")
        assert [a["severity"] for a in store.alerts] == ["high", "low", "high"]
        assert len({a["dedupe_key"] for a in store.alerts}) == 3

    def test_no_care_team_no_alert(self):
        store = FakeAlertStore(team=(P2,))
        out = rules.sweep(store, {P1: _assess(er_visit_30d=0.9)}, "v1")
        assert out["created"] == [] and store.alerts == [] and P1 not in store.state

    def test_a_lost_race_writes_nothing(self):
        store = FakeAlertStore()
        store.state[P1] = {"level": "low", "seq": 0}
        stale = {P1: {"level": "moderate", "seq": 3}}
        store.states = lambda: stale
        out = rules.sweep(store, {P1: _assess(er_visit_30d=0.9)}, "v1")
        assert out["created"] == [] and store.alerts == []

    def test_a_run_that_already_needs_outreach_at_the_first_sweep_is_recorded_not_raised(self):
        """Changed on purpose (review): the first sweep raises no outreach either, like risk levels."""
        store = FakeAlertStore(doses=_doses(P1, "furosemide", [1, 1, 0, 0, 0], start=date(2026, 5, 15)))
        first = rules.sweep(store, {}, "v1")
        assert first["created"] == [] and store.alerts == [] and first["outreach_recorded_silently"] == 1
        assert P1 in store.baselined and len(store.seen) == 1
        assert rules.sweep(store, {}, "v1")["created"] == []        # the same run stays silent

    def test_a_new_run_after_the_first_sweep_raises_exactly_one_item(self):
        store = FakeAlertStore(doses=_doses(P1, "furosemide", [1, 1, 1], start=date(2026, 5, 10)))
        assert rules.sweep(store, {}, "v1")["created"] == []
        store.doses += _doses(P1, "furosemide", [0, 0, 0], start=date(2026, 5, 15))
        created = rules.sweep(store, {}, "v1")["created"]
        assert [(a["kind"], a["route_role"]) for a in created] == [("missed_doses", "nurse")]
        assert created[0]["details"] == {"medication": "furosemide", "missed_in_a_row": 3,
                                         "first_missed": "2026-05-15", "last_missed": "2026-05-17"}
        assert rules.sweep(store, {}, "v1")["created"] == []

    def test_a_silent_run_ended_by_a_dose_then_a_new_run_raises_one(self):
        store = FakeAlertStore(doses=_doses(P1, "lisinopril", [1, 0, 0, 0], start=date(2026, 5, 10)))
        rules.sweep(store, {}, "v1")
        store.doses += _doses(P1, "lisinopril", [1, 0, 0, 0], start=date(2026, 5, 14))
        assert len(rules.sweep(store, {}, "v1")["created"]) == 1

    def test_a_run_of_eleven_or_more_misses_stays_one_item(self):
        doses = _doses(P1, "lisinopril", [1], start=date(2026, 5, 8))
        store = FakeAlertStore(doses=doses)
        rules.sweep(store, {}, "v1")                                    # first sweep: the baseline
        store.doses = doses + _doses(P1, "lisinopril", [0] * 11, start=date(2026, 5, 9))   # missed 5/9 to 5/19
        first = rules.sweep(store, {}, "v1")["created"]
        assert len(first) == 1 and first[0]["details"]["missed_in_a_row"] == 11
        # the run grows by 15 more misses, past any fixed window: same start, same item
        store.doses = store.doses + [{"patient_id": P1, "medication_name": "lisinopril", "taken": False,
                                      "event_date": date(2026, 5, 20) + timedelta(days=i)} for i in range(15)]
        store.anchor = date(2026, 6, 5)
        assert rules.sweep(store, {}, "v1")["created"] == []
        assert len(store.alerts) == 1 and store.alerts[0]["details"]["first_missed"] == "2026-05-09"

    def test_old_misses_make_no_item(self):
        store = FakeAlertStore(doses=_doses(P1, "furosemide", [1], start=date(2026, 2, 28)))
        rules.sweep(store, {}, "v1")
        store.doses += _doses(P1, "furosemide", [0, 0, 0, 0], start=date(2026, 3, 1))
        assert rules.sweep(store, {}, "v1")["created"] == [] and not store.seen

    def test_two_misses_or_a_low_risk_medicine_make_none(self):
        store = FakeAlertStore()
        rules.sweep(store, {}, "v1")                                    # first sweep: the baseline
        store.doses = (_doses(P1, "furosemide", [1, 0, 0], start=date(2026, 5, 16))
                       + _doses(P1, "omeprazole", [0, 0, 0, 0], start=date(2026, 5, 15))
                       + _doses(P3, "lisinopril", [0, 0, 0], start=date(2026, 5, 16)))
        assert rules.sweep(store, {}, "v1")["created"] == []


# ── the routes ────────────────────────────────────────────────────────────────

def _alert(**over):
    base = {"id": 7, "patient_id": P1, "mrn": "PC-0000001", "first_name": "Zelda", "last_name": "Quill",
            "kind": "risk_change", "severity": "high", "route_role": "physician",
            "details": {"from_level": None, "to_level": "high", "immediate": True,
                        "reasons": [{"target": "er_visit_30d", "probability": 0.3, "rule": "er_threshold"}]},
            "model_version": "v1", "created_at": datetime(2026, 12, 1, tzinfo=UTC),
            "acknowledged_at": None, "acknowledged_by": None}
    return {**base, **over}


OUTREACH = _alert(id=8, kind="missed_doses", route_role="nurse",
                  details={"medication": "furosemide", "missed_in_a_row": 3, "first_missed": "2026-05-03"})


@pytest.fixture()
def store():
    s = FakeAlertStore()
    routes.set_alert_store(s)
    yield s
    routes.set_alert_store(None)


@pytest.fixture()
def audit(monkeypatch):
    rows = []

    async def record(username, role, action, resource="", patient_id=None, details=None, ip="", user_agent=""):
        rows.append({"username": username, "action": action, "patient_id": patient_id, "details": details or {}})

    monkeypatch.setattr(routes, "log_audit", record)
    return rows


def _get(client, user, **params):
    token = login(client, user).json()["token"]
    return client.get("/care-alerts", params=params, headers=auth_header(token))


class TestRoutes:
    def test_physician_sees_name_and_scores_for_its_care_team(self, client, store, audit):
        store.listed = [_alert()]
        body = _get(client, "physician").json()
        a = body["alerts"][0]
        assert a["name"] == "Zelda Quill" and a["details"]["reasons"][0]["probability"] == 0.3 and a["immediate"]
        assert store.list_args == {"username": "physician", "role": "physician", "all_patients": False,
                                   "limit": 100, "include_acknowledged": False}
        assert audit[-1]["action"] == "view_care_alerts" and audit[-1]["details"] == {"rows_returned": 1}

    def test_nurse_sees_the_medication_of_an_outreach_item(self, client, store, audit):
        store.listed = [OUTREACH]
        a = _get(client, "nurse").json()["alerts"][0]
        assert a["details"] == {"medication": "furosemide", "missed_in_a_row": 3, "first_missed": "2026-05-03"}

    def test_coordinator_sees_no_scores(self, client, store, audit):
        store.listed = [_alert(severity="low", route_role="coordinator",
                               details={"from_level": "high", "to_level": "low", "reasons": []})]
        a = _get(client, "coordinator").json()["alerts"][0]
        assert a["details"] == {"from_level": "high", "to_level": "low"} and a["name"] == "Zelda Quill"

    def test_admin_sees_mrn_only(self, client, store, audit):
        store.listed = [_alert(), OUTREACH]
        body = _get(client, "admin").json()
        assert body["deidentified"] is True and store.list_args["all_patients"] is True
        text = str(body["alerts"])
        assert "Zelda" not in text and "Quill" not in text and P1 not in text and "furosemide" not in text
        assert {a["mrn"] for a in body["alerts"]} == {"PC-0000001"}

    @pytest.mark.parametrize("user", ["pharmacist", "patient1"])
    def test_roles_without_alerts_are_refused(self, client, store, audit, user):
        assert _get(client, user).status_code == 403

    def test_acknowledge_is_audited(self, client, store, audit, monkeypatch):
        monkeypatch.setitem(auth.USERS, "dr.real", {"password": auth.pwd_ctx.hash("a long password"),
                                                    "role": "physician", "name": "Dr. Real", "demo": False})
        store.ack_result = {"id": 7, "patient_id": P1, "kind": "risk_change", "severity": "high"}
        token = client.post("/auth/login", json={"username": "dr.real", "password": "a long password"}).json()["token"]
        r = client.post("/care-alerts/7/acknowledge", headers=auth_header(token))
        assert r.status_code == 200 and store.ack_args == (7, "dr.real", "physician")
        assert audit[-1]["action"] == "acknowledge_care_alert" and audit[-1]["patient_id"] == P1

    def test_acknowledge_outside_scope_is_not_found(self, client, store, audit, monkeypatch):
        monkeypatch.setitem(auth.USERS, "rn.real", {"password": auth.pwd_ctx.hash("a long password"),
                                                    "role": "nurse", "name": "RN Real", "demo": False})
        token = client.post("/auth/login", json={"username": "rn.real", "password": "a long password"}).json()["token"]
        assert client.post("/care-alerts/7/acknowledge", headers=auth_header(token)).status_code == 404

    def test_a_shared_demo_login_cannot_acknowledge(self, client, store, audit):
        store.ack_result = {"id": 7, "patient_id": P1, "kind": "risk_change", "severity": "high"}
        token = login(client, "physician").json()["token"]
        assert client.post("/care-alerts/7/acknowledge", headers=auth_header(token)).status_code == 403
        assert not hasattr(store, "ack_args")

    def test_admin_never_acknowledges(self, client, store, audit):
        token = login(client, "admin").json()["token"]
        assert client.post("/care-alerts/7/acknowledge", headers=auth_header(token)).status_code == 403

    def test_read_only_demo_cannot_acknowledge(self, client, store, audit, monkeypatch):
        monkeypatch.setattr(auth.settings, "demo_read_only", True)
        token = login(client, "physician").json()["token"]
        assert client.post("/care-alerts/7/acknowledge", headers=auth_header(token)).status_code == 403

    def test_refused_requests_are_in_the_audit_trail(self, client, store, audit, refusals):
        _get(client, "pharmacist")
        assert any(r["resource"] == "/care-alerts" for r in refusals.rows)


# ── the ops route ─────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def trained(tmp_path_factory):
    model_dir = tmp_path_factory.mktemp("alert-models")
    df, info = tr.load_memory(n=600, seed=5)
    tr.run(df, info, model_dir, version="v1")
    return model_dir, df


class TestOpsRoute:
    def test_needs_the_ops_token(self, client, store, audit):
        import app.main as m
        with patch.object(m.settings, "ops_token", TOKEN):
            assert client.post("/ops/alerts/evaluate").status_code == 401

    def test_sweeps_the_live_population_once(self, client, store, audit, trained):
        import app.main as m
        model_dir, df = trained
        m.apply_bundle(*artifacts.load_bundle(model_dir))
        try:
            store.team = set(df.patient_id.iloc[:200])
            with patch.object(m.settings, "ops_token", TOKEN), patch.object(drift, "load_live", return_value=df):
                first = client.post("/ops/alerts/evaluate", headers=auth_header(TOKEN))
                second = client.post("/ops/alerts/evaluate", headers=auth_header(TOKEN))
        finally:
            m.MODELS.clear()
            m.DRIFT_BASELINE.clear()
        assert first.status_code == 200 and first.json()["assessed"] == 200
        assert first.json()["created"] == 0 and first.json()["first_seen"] == 200 and store.alerts == []
        assert sum(first.json()["levels"].values()) == 200
        assert second.json()["created"] == 0 and second.json()["level_changes"] == 0
        # one summary row per sweep, none per alert
        summaries = [r for r in audit if r["action"] == "evaluate_care_alerts"]
        assert len(summaries) == 2 and summaries[0]["details"]["levels"] == first.json()["levels"]
        assert not [r for r in audit if r["action"] == "create_care_alert"]

    def test_without_models_it_refuses(self, client, store, audit):
        import app.main as m
        with patch.object(m.settings, "ops_token", TOKEN), patch.object(m, "log_audit", new_callable=AsyncMock):
            assert client.post("/ops/alerts/evaluate", headers=auth_header(TOKEN)).status_code == 503
