"""Admin oversight: against-model and overdue logic on fixed clocks, decision rules, MRN-only rows."""
import asyncio
import json
import os
import uuid
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import app.data.database_pg as db
from app.services import oversight

NOW = datetime(2026, 11, 28, 12, 0, 0)
TH = {"er_visit_30d": 0.30, "care_need_30d": 0.40, "care_need_90d": 0.50}
PHI_KEYS = {"patient_id", "first_name", "last_name", "patient_name", "name", "date_of_birth", "dob",
            "email", "phone", "address_city", "address_zip"}


def rec(status="pending", p=0.6, target="care_need_30d", created=NOW - timedelta(days=5), **kw):
    base = {"recommendation_id": uuid.uuid4(), "patient_id": uuid.uuid4(), "mrn": "PC-0000042",
            "prediction_type": target, "predicted_probability": p, "recommended_visit_type": "primary_care",
            "recommended_window_start": date(2026, 11, 23), "recommended_window_end": date(2026, 11, 30),
            "status": status, "actioned_by": None, "actioned_at": None, "modification_reason": None,
            "created_at": created}
    return {**base, **kw}


class TestValidateDecision:
    def test_approve_needs_no_reason(self):
        assert oversight.validate_decision("approved", "dr.lee") == ""

    @pytest.mark.parametrize("action", ["rejected", "modified"])
    @pytest.mark.parametrize("reason", ["", "   ", None, "no"])
    def test_reject_and_modify_need_a_reason(self, action, reason):
        with pytest.raises(oversight.DecisionError):
            oversight.validate_decision(action, "dr.lee", reason)

    def test_reason_is_trimmed(self):
        assert oversight.validate_decision("rejected", "dr.lee", "  seen yesterday  ") == "seen yesterday"

    @pytest.mark.parametrize("actor", ["", "  ", None])
    def test_who_decided_is_required(self, actor):
        with pytest.raises(oversight.DecisionError):
            oversight.validate_decision("approved", actor)

    def test_unknown_verb(self):
        with pytest.raises(oversight.DecisionError):
            oversight.validate_decision("auto-schedule", "dr.lee")

    def test_record_decision_goes_through_the_existing_function(self, monkeypatch):
        action = AsyncMock(return_value={"recommendation_id": "r", "status": "rejected"})
        monkeypatch.setattr(db, "action_scheduling_recommendation", action)
        rid = str(uuid.uuid4())
        out = asyncio.run(oversight.record_decision(rid, "rejected", " dr.lee ", " patient declined ",
                                                    "patient_preference"))
        assert out["status"] == "rejected"
        action.assert_awaited_once_with(rid, "rejected", "dr.lee", "patient declined",
                                        reason_category="patient_preference")

    def test_record_decision_without_reason_never_writes(self, monkeypatch):
        action = AsyncMock()
        monkeypatch.setattr(db, "action_scheduling_recommendation", action)
        with pytest.raises(oversight.DecisionError):
            asyncio.run(oversight.record_decision(str(uuid.uuid4()), "modified", "dr.lee", ""))
        action.assert_not_awaited()


class TestReasonCategory:
    @pytest.mark.parametrize("action", ["rejected", "modified"])
    @pytest.mark.parametrize("category", [None, "", "because", "Clinical_Judgement"])
    def test_reject_and_modify_need_a_known_category(self, action, category):
        with pytest.raises(oversight.DecisionError):
            oversight.validate_category(action, category)

    @pytest.mark.parametrize("category", oversight.REASON_CATEGORIES)
    def test_known_categories(self, category):
        assert oversight.validate_category("rejected", f" {category} ") == category

    def test_approve_drops_any_category(self):
        assert oversight.validate_category("approved", "other") is None

    def test_record_decision_without_category_never_writes(self, monkeypatch):
        action = AsyncMock()
        monkeypatch.setattr(db, "action_scheduling_recommendation", action)
        with pytest.raises(oversight.DecisionError):
            asyncio.run(oversight.record_decision(str(uuid.uuid4()), "rejected", "dr.lee", "seen in clinic"))
        action.assert_not_awaited()

    def test_admin_row_has_the_category_not_the_text(self):
        row = oversight.admin_row(rec("rejected", modification_reason="patient said no on the phone",
                                      reason_category="patient_preference"), TH)
        assert row["reason_category"] == "patient_preference" and "reason" not in row
        assert "on the phone" not in json.dumps(row, default=str)


class TestAgainstModel:
    def test_rejected_or_modified_at_or_above_threshold(self):
        assert oversight.is_against_model(rec("rejected", p=0.40), TH)       # exactly at threshold
        assert oversight.is_against_model(rec("modified", p=0.9), TH)
        assert not oversight.is_against_model(rec("rejected", p=0.39), TH)
        assert not oversight.is_against_model(rec("approved", p=0.9), TH)
        assert not oversight.is_against_model(rec("pending", p=0.9), TH)

    def test_each_target_uses_its_own_threshold(self):
        assert oversight.is_against_model(rec("rejected", p=0.35, target="er_visit_30d"), TH)
        assert not oversight.is_against_model(rec("rejected", p=0.35, target="care_need_90d"), TH)

    def test_query_filters_sorts_and_deidentifies(self, monkeypatch):
        rows = [rec("rejected", p=0.9, actioned_at=NOW - timedelta(days=2), actioned_by="dr.a",
                    modification_reason="seen in clinic", first_name="Ana", last_name="Diaz"),
                rec("modified", p=0.5, actioned_at=NOW - timedelta(days=1), actioned_by="dr.b"),
                rec("rejected", p=0.1, actioned_at=NOW)]
        monkeypatch.setattr(oversight, "_fetch_recommendations", AsyncMock(return_value=rows))
        monkeypatch.setattr(oversight, "_open_flag_ids", AsyncMock(return_value={str(rows[0]["recommendation_id"])}))
        out = asyncio.run(oversight.decisions_against_model(TH))
        assert [r["decided_by"] for r in out] == ["dr.b", "dr.a"]       # latest decision first
        assert out[1]["flagged_for_review"] and not out[0]["flagged_for_review"]
        assert out[1]["threshold"] == 0.40
        assert "reason" not in out[1] and "seen in clinic" not in json.dumps(out, default=str)   # category only
        assert not PHI_KEYS & {k for r in out for k in r}
        assert "Ana" not in json.dumps(out, default=str) and "Diaz" not in json.dumps(out, default=str)


class TestOverdue:
    def test_more_than_three_days_pending_and_flagged(self):
        assert oversight.is_overdue(rec(created=NOW - timedelta(days=3, minutes=1)), TH, NOW)
        assert not oversight.is_overdue(rec(created=NOW - timedelta(days=3)), TH, NOW)   # exactly 3 days
        assert not oversight.is_overdue(rec(created=NOW - timedelta(days=1)), TH, NOW)
        assert not oversight.is_overdue(rec(p=0.2), TH, NOW)                              # not high risk
        assert not oversight.is_overdue(rec("approved"), TH, NOW)

    def test_query_uses_the_given_clock_and_oldest_first(self, monkeypatch):
        old, older = rec(created=NOW - timedelta(days=4)), rec(created=NOW - timedelta(days=9))
        fetch = AsyncMock(return_value=[old, older, rec(p=0.1)])
        monkeypatch.setattr(oversight, "_fetch_recommendations", fetch)
        monkeypatch.setattr(oversight, "_open_flag_ids", AsyncMock(return_value=set()))
        db_now = AsyncMock()
        monkeypatch.setattr(oversight, "_db_now", db_now)
        out = asyncio.run(oversight.overdue_high_risk(TH, now=NOW))
        assert [r["days_pending"] for r in out] == [9.0, 4.0]
        assert fetch.await_args.kwargs["created_before"] == NOW - timedelta(days=3)
        db_now.assert_not_awaited()


class TestAdminRows:
    def test_allowlist_keeps_mrn_and_drops_identifiers(self):
        row = oversight.admin_row(rec(first_name="Ana", last_name="Diaz", date_of_birth=date(1950, 1, 2),
                                      email="ana@example.com", phone="555-0100"), TH, now=NOW)
        assert row["mrn"] == "PC-0000042"
        assert not PHI_KEYS & set(row)
        text = json.dumps(row, default=str)
        for value in ("Ana", "Diaz", "1950-01-02", "ana@example.com", "555-0100"):
            assert value not in text

    def test_no_mrn_yet_is_none_not_an_identifier(self):
        r = rec()
        del r["mrn"]
        row = oversight.admin_row(r, TH)
        assert row["mrn"] is None and str(r["patient_id"]) not in json.dumps(row, default=str)


class TestFlagValidation:
    @pytest.mark.parametrize("who,reason", [("", "check dosing"), ("admin", ""), ("admin", "ok")])
    def test_flag_needs_who_and_reason(self, who, reason):
        with pytest.raises(oversight.DecisionError):
            oversight.validate_flag(who, reason)

    def test_bad_id_is_not_found(self):
        out = asyncio.run(oversight.flag_for_physician_review("not-a-uuid", "admin", "check dosing"))
        assert out == {"error": "Recommendation not found"}


def test_model_thresholds_from_bundle():
    models = {"er_visit_30d": {"model": SimpleNamespace(threshold=0.31)}, "care_need_30d": {"model": None}}
    assert oversight.model_thresholds(models) == {"er_visit_30d": 0.31}


# Opt-in: a throwaway Postgres, in a fresh schema that is dropped afterwards.
PG_URL = os.getenv("PC_TEST_DATABASE_URL")


@pytest.mark.skipif(not PG_URL, reason="set PC_TEST_DATABASE_URL to a throwaway Postgres")
def test_oversight_on_postgres_with_mrn(monkeypatch):
    from sqlalchemy import make_url, text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.data.models_pg import Base

    schema = f"pc_oversight_test_{uuid.uuid4().hex[:8]}"
    url = make_url(PG_URL).set(drivername="postgresql+asyncpg")

    async def run():
        admin = create_async_engine(url)
        async with admin.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
        engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
        factory = async_sessionmaker(engine, expire_on_commit=False)
        monkeypatch.setattr(db, "_async_engine", engine)
        monkeypatch.setattr(db, "_async_session_factory", factory)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)   # patients.mrn is in the model now
            pid = uuid.uuid4()
            async with factory() as s:
                await s.execute(text("INSERT INTO patients (patient_id, first_name, last_name, date_of_birth, age, mrn) "
                                     "VALUES (:p, 'Ana', 'Diaz', '1950-01-02', 76, 'PC-0000007')"), {"p": pid})
                await s.commit()
            ids = {}
            for key, status, p, age_days in [("against", "rejected", 0.9, 1), ("agreed", "rejected", 0.1, 1),
                                              ("overdue", "pending", 0.8, 5), ("fresh", "pending", 0.8, 1)]:
                ids[key] = (await db.create_scheduling_recommendation(
                    str(pid), "care_need_30d", p, "primary_care", date(2026, 11, 1), date(2026, 11, 8)))["recommendation_id"]
                async with factory() as s:
                    await s.execute(text("UPDATE scheduling_recommendations SET status = :st, created_at = :c, "
                                         "actioned_by = :by, modification_reason = :r WHERE recommendation_id = :id"),
                                    {"st": status, "c": NOW - timedelta(days=age_days), "id": uuid.UUID(ids[key]),
                                     "by": "dr.lee" if status != "pending" else None,
                                     "r": "seen last week" if status != "pending" else None})
                    await s.commit()
            against = await oversight.decisions_against_model(TH)
            overdue = await oversight.overdue_high_risk(TH, now=NOW)
            flag = await oversight.flag_for_physician_review(ids["overdue"], "admin", "please review this")
            flags = await oversight.list_flags()
            overdue_after = await oversight.overdue_high_risk(TH, now=NOW)
            resolved = await oversight.resolve_flag(flag["flag_id"])
            open_after = await oversight.list_flags()
            return ids, against, overdue, flag, flags, overdue_after, resolved, open_after
        finally:
            await engine.dispose()
            async with admin.begin() as conn:
                await conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
            await admin.dispose()

    ids, against, overdue, flag, flags, overdue_after, resolved, open_after = asyncio.run(run())
    assert [r["recommendation_id"] for r in against] == [ids["against"]]
    assert against[0]["decided_by"] == "dr.lee" and against[0]["mrn"] == "PC-0000007"
    assert [r["recommendation_id"] for r in overdue] == [ids["overdue"]]
    assert flag["status"] == "flagged"
    assert flags[0]["mrn"] == "PC-0000007" and flags[0]["recommendation_status"] == "pending"
    assert overdue_after[0]["status"] == "pending" and overdue_after[0]["flagged_for_review"]  # flag reopens nothing
    assert resolved["resolved_at"] and open_after == []
    text_out = json.dumps([against, overdue, flags], default=str)
    for value in ("Ana", "Diaz", "1950-01-02", "seen last week"):
        assert value not in text_out
