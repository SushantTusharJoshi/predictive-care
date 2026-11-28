"""Write paths on a real Postgres, each on the schema the API creates at startup (the pg_db fixture runs init_db).

Covers what was only tested with fakes: the startup migrations (run twice, and on an older schema), sign-up
(#55), staff invites (#54), approvals and oversight (#45, #49), refill flags and booked visits (#47), and
notifications and password resets (#51). Skipped unless PC_TEST_DATABASE_URL is set (see tests/conftest.py).
"""
import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text

import app.data.database_pg as db
from app.data.assign_care_teams import team_for

pytestmark = pytest.mark.postgres

# An address of 137 characters: valid (at most 254), longer than the old VARCHAR(100) name columns.
LONG_EMAIL = "a" * 64 + "@" + "b" * 60 + ".example.org"


def _patient(conn, first="Ana", last="Diaz", mrn=None) -> uuid.UUID:
    pid = uuid.uuid4()
    conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name, age) VALUES (:p, :f, :l, 70)"),
                 {"p": pid, "f": first, "l": last})
    if mrn:
        conn.execute(text("UPDATE patients SET mrn = :m WHERE patient_id = :p"), {"m": mrn, "p": pid})
    return pid


def _rec(pg_db, pid, visit_type="primary_care", start=None) -> str:
    start = start or date.today() + timedelta(days=3)
    return pg_db.run(db.create_scheduling_recommendation(str(pid), "care_need_30d", 0.8, visit_type,
                                                         start, start + timedelta(days=7)))["recommendation_id"]


def _columns(conn, table) -> dict:
    return {r.column_name: r for r in conn.execute(text(
        "SELECT column_name, is_nullable, column_default, character_maximum_length "
        "FROM information_schema.columns WHERE table_name = :t"), {"t": table})}


# ━━━ startup migrations ━━━

def test_startup_migrations_are_idempotent(pg_db):
    with pg_db.sync.begin() as conn:
        first = _patient(conn)
    pg_db.init_db()
    pg_db.init_db()
    with pg_db.sync.begin() as conn:
        second = _patient(conn)
        mrns = dict(conn.execute(text("SELECT patient_id, mrn FROM patients")).all())
        patients = _columns(conn, "patients")
        idx = {r[0] for r in conn.execute(text("SELECT indexname FROM pg_indexes WHERE tablename IN "
                                               "('patients', 'patient_accounts')"))}
        assert _columns(conn, "scheduling_recommendations")["reason_category"].character_maximum_length == 30
        assert _columns(conn, "password_resets")["username"].character_maximum_length == 300
        assert "password_hash" in _columns(conn, "patient_accounts")
    # the MRN sequence keeps counting across restarts: no MRN is handed out twice
    assert mrns[first] == "PC-0000001" and mrns[second] == "PC-0000002"
    assert patients["mrn"].is_nullable == "NO" and "patient_mrn_seq" in patients["mrn"].column_default
    assert "'synthetic'" in patients["source"].column_default and "phone" in patients
    assert {"ux_patients_mrn", "uq_patient_accounts_patient_id"} <= idx


def test_startup_migrations_upgrade_an_older_schema(pg_db):
    """A database from before the migrations: they add the columns, number the patient and widen names."""
    with pg_db.sync.begin() as conn:
        conn.execute(text("ALTER TABLE patients ALTER COLUMN mrn DROP NOT NULL, ALTER COLUMN mrn DROP DEFAULT"))
        conn.execute(text("ALTER TABLE patients DROP COLUMN source, DROP COLUMN phone"))
        conn.execute(text("ALTER TABLE patients DROP COLUMN mrn"))
        conn.execute(text("ALTER TABLE scheduling_recommendations DROP COLUMN reason_category"))
        conn.execute(text("ALTER TABLE patient_accounts DROP COLUMN password_hash"))
        conn.execute(text("DROP INDEX uq_patient_accounts_patient_id"))
        conn.execute(text("ALTER TABLE password_resets ALTER COLUMN username TYPE VARCHAR(100)"))
        conn.execute(text("ALTER TABLE care_team ALTER COLUMN staff_username TYPE VARCHAR(100)"))
        conn.execute(text("DROP SEQUENCE patient_mrn_seq"))
        pid = uuid.uuid4()
        conn.execute(text("INSERT INTO patients (patient_id, first_name, last_name) VALUES (:p, 'Old', 'Row')"),
                     {"p": pid})
    pg_db.init_db()
    pg_db.init_db()
    with pg_db.sync.connect() as conn:
        row = conn.execute(text("SELECT mrn, source, phone FROM patients WHERE patient_id = :p"), {"p": pid}).one()
        assert "reason_category" in _columns(conn, "scheduling_recommendations")
        assert "password_hash" in _columns(conn, "patient_accounts")
        assert _columns(conn, "password_resets")["username"].character_maximum_length == 300
        assert _columns(conn, "care_team")["staff_username"].character_maximum_length == 254
    assert (row.mrn, row.source, row.phone) == ("PC-0000001", "synthetic", None)


# ━━━ sign-up (#55) ━━━

def test_signup_creates_patient_mrn_care_team_visit_and_account(pg_db):
    from app.data.patient_accounts import SqlPatientAccounts, lookup_login
    from app.services.auth import pwd_ctx
    from app.services.onboarding import EmailAlreadyLinked, SignupProfile

    with pg_db.sync.begin() as conn:
        _patient(conn, mrn="PC-0000041")
    pg_db.init_db()  # startup moves the sequence past the highest MRN in use
    accounts = SqlPatientAccounts()
    hashed = pwd_ctx.hash("a-long-demo-password")
    visit = date.today() + timedelta(days=10)
    profile = SignupProfile(first_name="Lena", last_name="Park", date_of_birth=date(1980, 5, 6),
                            phone="5550100", visit_type="primary_care", visit_date=visit, password_hash=hashed)
    ref = pg_db.run(accounts.create_signup_patient("Lena.Park@Example.org", profile))
    assert ref.mrn == "PC-0000042"
    with pytest.raises(EmailAlreadyLinked):
        pg_db.run(accounts.create_signup_patient("lena.park@example.org", SignupProfile()))
    bare = pg_db.run(accounts.create_signup_patient(LONG_EMAIL, SignupProfile()))  # nothing optional entered

    pid = uuid.UUID(ref.patient_id)
    with pg_db.sync.connect() as conn:
        p = conn.execute(text("SELECT * FROM patients WHERE patient_id = :p"), {"p": pid}).mappings().one()
        team = set(conn.execute(text("SELECT staff_username, role FROM care_team WHERE patient_id = :p"),
                                {"p": pid}).all())
        visits = conn.execute(text("SELECT visit_type, visit_date FROM signup_visits WHERE patient_id = :p"),
                              {"p": pid}).all()
        acct = conn.execute(text("SELECT * FROM patient_accounts WHERE patient_id = :p"), {"p": pid}).mappings().one()
        signups = conn.execute(text("SELECT count(*) FROM patients WHERE source = 'signup'")).scalar()
        bare_row = conn.execute(text("SELECT mrn, first_name FROM patients WHERE patient_id = :p"),
                                {"p": uuid.UUID(bare.patient_id)}).one()
        clinical = sum(conn.execute(text(f"SELECT count(*) FROM {t} WHERE patient_id IN (:a, :b)"),
                                    {"a": pid, "b": uuid.UUID(bare.patient_id)}).scalar()
                       for t in ("diagnoses", "medications", "encounters", "lab_results", "vitals"))
    assert (p["source"], p["mrn"], p["first_name"], p["last_name"], p["phone"]) == \
        ("signup", "PC-0000042", "Lena", "Park", "5550100")
    assert p["date_of_birth"] == date(1980, 5, 6) and p["age"] is not None
    # not entered at sign-up, so unknown: not a non-smoker with no social risks
    assert (p["smoker"], p["n_sdoh_risks"], p["sdoh_risk_factors"]) == (None, None, None)
    assert team == set(team_for(ref.patient_id)) and len(team) == 4
    assert visits == [("primary_care", visit)]
    assert acct["username"] == acct["email"] == "lena.park@example.org" and acct["email_verified_at"] is not None
    assert pwd_ctx.verify("a-long-demo-password", acct["password_hash"])
    assert signups == 2, "the rejected duplicate left no patient row behind"
    # a sequence value is not given back by a rolled-back sign-up, so the next MRN may skip one; never reused
    assert bare_row.mrn > "PC-0000042" and bare_row.first_name == "" and clinical == 0
    assert lookup_login(" LENA.PARK@example.org ")["username"] == "lena.park@example.org"
    assert pg_db.run(db.signup_visits_for([pid]))[str(pid)][0]["visit_date"] == str(visit)


# ━━━ staff invites (#54) ━━━

def test_staff_invite_store_and_account_creation(pg_db):
    from app.data.models_staff import SqlInviteStore, SqlStaffDirectory, lookup_staff_login
    from app.services.staff_invites import AccountExists, InviteRecord

    store, directory = SqlInviteStore(), SqlStaffDirectory()
    now = datetime.now(UTC)
    with pg_db.sync.begin() as conn:
        pid = _patient(conn, mrn="PC-0000007")

    def invite(email, token, **kw):
        rec = InviteRecord(id=str(uuid.uuid4()), email=email, role="nurse", token_sha256=token, invited_by="admin",
                           created_at=now, expires_at=now + timedelta(hours=48), care_team_mrns=["PC-0000007"], **kw)
        pg_db.run(store.add(rec))
        return rec

    first = invite(LONG_EMAIL, "a" * 64)
    second = invite("rn.new@example.org", "b" * 64, same_team_as="rn.williams")
    got = pg_db.run(store.get_by_hash("a" * 64))
    assert got.email == LONG_EMAIL and got.care_team_mrns == ["PC-0000007"] and got.status(now) == "pending"
    assert pg_db.run(store.get(second.id)).same_team_as == "rn.williams"
    assert {r.id for r in pg_db.run(store.list_recent(10))} == {first.id, second.id}
    assert pg_db.run(store.has_pending(LONG_EMAIL, now))
    assert pg_db.run(store.mark_accepted(first.id, now)) is True
    assert pg_db.run(store.mark_accepted(first.id, now)) is False      # used once
    assert pg_db.run(store.mark_revoked(first.id, now)) is False       # an accepted invite stays accepted
    assert pg_db.run(store.mark_revoked(second.id, now)) is True
    assert not pg_db.run(store.has_pending(LONG_EMAIL, now))
    assert pg_db.run(store.get(second.id)).status(now) == "revoked"

    assert pg_db.run(directory.patient_id_for_mrn("pc-0000007")) == str(pid)
    pg_db.run(directory.create_account(LONG_EMAIL, "nurse", "$2b$12$hash", "admin", [str(pid)]))
    with pytest.raises(AccountExists):
        pg_db.run(directory.create_account(LONG_EMAIL, "nurse", "$2b$12$hash", "admin", []))
    assert pg_db.run(directory.account_exists(LONG_EMAIL.upper()))
    assert pg_db.run(directory.staff_role(LONG_EMAIL)) == "nurse"
    assert pg_db.run(directory.team_of(LONG_EMAIL)) == [str(pid)]
    assert pg_db.run(db.care_team_has(LONG_EMAIL, str(pid)))
    assert lookup_staff_login(LONG_EMAIL)["role"] == "nurse"
    with pg_db.sync.connect() as conn:
        assert conn.execute(text("SELECT invited_by FROM staff_accounts")).scalar() == "admin"


# ━━━ approvals and oversight (#45, #49) ━━━

def test_decisions_flags_and_queue_on_postgres(pg_db):
    from app.services import approvals, oversight

    with pg_db.sync.begin() as conn:
        pid = _patient(conn, mrn="PC-0000009")
    approve, reject, modify = _rec(pg_db, pid), _rec(pg_db, pid), _rec(pg_db, pid)
    flag = pg_db.run(oversight.flag_for_physician_review(approve, "admin", "please look again"))
    assert pg_db.run(approvals.open_flags_for([approve]))[approve]["flag_id"] == flag["flag_id"]
    assert pg_db.run(approvals.flag_recommendation_id(flag["flag_id"])) == approve

    # an invited physician acts under the email address that is their username
    done = pg_db.run(oversight.record_decision(approve, "approved", LONG_EMAIL))
    assert pg_db.run(approvals.resolve_open_flags(approve)) == 1
    assert pg_db.run(approvals.resolve_open_flags(approve)) == 0
    pg_db.run(oversight.record_decision(reject, "rejected", "dr.patel", "seen last week",
                                        reason_category=oversight.REASON_CATEGORIES[0]))
    pg_db.run(oversight.record_decision(modify, "modified", "dr.patel", "move to next month",
                                        reason_category=oversight.REASON_CATEGORIES[0]))
    pg_db.run(db.log_hitl_action(str(pid), LONG_EMAIL, "approve", "care_need_30d", 0.8, None, "", ""))

    assert done == {"recommendation_id": approve, "status": "approved"}
    queue = pg_db.run(approvals.list_queue(["approved", "modified", "rejected"], care_team_of=None))
    assert {r["recommendation_id"] for r in queue} == {approve, reject, modify}
    assert all(r["mrn"] == "PC-0000009" for r in queue)
    assert pg_db.run(approvals.list_queue(["pending"], care_team_of=None)) == []
    assert pg_db.run(oversight.list_flags()) == []
    with pg_db.sync.connect() as conn:
        rows = {str(r.recommendation_id): r for r in conn.execute(text(
            "SELECT recommendation_id, status, actioned_by, actioned_at, modification_reason, reason_category "
            "FROM scheduling_recommendations"))}
        hitl = conn.execute(text("SELECT clinician_username FROM hitl_actions")).scalar()
        resolved = conn.execute(text("SELECT resolved_at FROM approval_flags")).scalar()
    assert rows[approve].actioned_by == LONG_EMAIL and rows[approve].actioned_at is not None
    assert (rows[reject].status, rows[reject].reason_category) == ("rejected", oversight.REASON_CATEGORIES[0])
    assert rows[modify].modification_reason == "move to next month"
    assert hitl == LONG_EMAIL and resolved is not None
    # care-team scoping on the real care_team table
    pg_db.run(db.ensure_care_team(str(pid), creator=LONG_EMAIL, creator_role="physician"))
    assert len(pg_db.run(approvals.list_queue(["approved"], care_team_of=LONG_EMAIL))) == 1
    assert pg_db.run(approvals.list_queue(["approved"], care_team_of="nobody")) == []


# ━━━ refill flags and booked visits (#47) ━━━

def test_refill_flags_and_scheduled_visits(pg_db):
    from app.data import portal_store
    from app.services import approvals

    with pg_db.sync.begin() as conn:
        pid = _patient(conn, mrn="PC-0000011")
        conn.execute(text("INSERT INTO medications (medication_id, patient_id, medication_name, active) "
                          "VALUES (:m, :p, 'metformin', true)"), {"m": uuid.uuid4(), "p": pid})
    assert pg_db.run(portal_store.patient_has_medication(str(pid), "metformin"))
    assert not pg_db.run(portal_store.patient_has_medication(str(pid), "warfarin"))
    flag = pg_db.run(portal_store.create_refill_flag(str(pid), "metformin", "late_refill", "", LONG_EMAIL))
    assert flag["status"] == "open" and isinstance(flag["flag_id"], int)

    rec = _rec(pg_db, pid)
    with pytest.raises(portal_store.NotSchedulable):
        pg_db.run(portal_store.schedule_visit(rec, date.today() + timedelta(days=5), "coordinator"))
    pg_db.run(db.action_scheduling_recommendation(rec, "approved", "dr.patel"))
    day1, day2 = date.today() + timedelta(days=5), date.today() + timedelta(days=6)
    pg_db.run(portal_store.schedule_visit(rec, day1, LONG_EMAIL))
    moved = pg_db.run(portal_store.schedule_visit(rec, day2, "coordinator"))     # moving updates the one row
    assert moved == {"recommendation_id": rec, "status": "approved", "visit_date": str(day2)}

    visits = pg_db.run(portal_store.visits_for([pid]))[str(pid)]
    assert [v["visit_date"] for v in visits] == [str(day2)]
    assert pg_db.run(db.get_upcoming_visits(str(pid)))[0]["visit_date"] == str(day2)
    queued = pg_db.run(approvals.list_queue(["approved"], care_team_of=None))
    assert (queued[0]["scheduled_for"], queued[0]["scheduled_by"]) == (str(day2), "coordinator")
    contacts = pg_db.run(portal_store.care_team_contacts())
    assert contacts[0]["mrn"] == "PC-0000011" and contacts[0]["upcoming_visits"][0]["visit_date"] == str(day2)
    with pg_db.sync.connect() as conn:
        booked = conn.execute(text("SELECT count(*), max(scheduled_by) FROM scheduled_visits")).one()
        stored = conn.execute(text("SELECT note, flagged_by, resolved_at FROM refill_flags")).one()
    assert tuple(booked) == (1, "coordinator")
    assert (stored.note, stored.flagged_by, stored.resolved_at) == (None, LONG_EMAIL, None)


# ━━━ notifications and password resets (#51) ━━━

def test_notification_log_preferences_and_appointments(pg_db):
    from app.data.notifications_store import SqlNotificationLog, SqlNotificationSource, SqlPreferenceStore
    from app.data.patient_accounts import SqlPatientAccounts

    with pg_db.sync.begin() as conn:
        pid, other = _patient(conn), _patient(conn)
        conn.execute(text("INSERT INTO medications (medication_id, patient_id, medication_name, active, "
                          "reminder_time_1) VALUES (:m, :p, 'lisinopril', true, '08:00')"),
                     {"m": uuid.uuid4(), "p": pid})
    pg_db.run(SqlPatientAccounts().link_patient_account("pat@example.org", str(pid)))
    now = datetime.now(UTC)

    log = SqlNotificationLog()
    first = pg_db.run(log.claim("appointment", str(pid), "rec-1", "2026-12-01", now))
    assert isinstance(first, int)
    assert pg_db.run(log.claim("appointment", str(pid), "rec-1", "2026-12-01", now)) is None   # one send per window
    assert isinstance(pg_db.run(log.claim("appointment", str(pid), "rec-1", "2026-12-02", now)), int)
    pg_db.run(log.record_sent(first, "m" * 300))
    pg_db.run(log.release(first))
    assert isinstance(pg_db.run(log.claim("appointment", str(pid), "rec-1", "2026-12-01", now)), int)
    assert pg_db.run(log.count_since(now - timedelta(minutes=1))) == 2

    prefs = SqlPreferenceStore()
    assert pg_db.run(prefs.get(str(pid))).appointment_emails is True
    assert pg_db.run(prefs.update(str(pid), dose_emails=True)).dose_emails is True
    after = pg_db.run(prefs.update(str(pid), appointment_emails=False))          # an upsert keeps the other one
    assert (after.appointment_emails, after.dose_emails) == (False, True)
    many = pg_db.run(prefs.get_many({str(pid), str(other)}))
    assert many[str(other)].appointment_emails is True and many[str(pid)].appointment_emails is False

    source = SqlNotificationSource()
    window = date.today() + timedelta(days=3)
    rec = _rec(pg_db, pid, start=window)
    _rec(pg_db, other, start=window)                                      # no account: never reminded
    assert pg_db.run(source.approved_appointments(window, window)) == []  # still pending
    pg_db.run(db.action_scheduling_recommendation(rec, "approved", "dr.patel"))
    due = pg_db.run(source.approved_appointments(window, window))
    assert [(d.recommendation_id, d.email, d.visit_date) for d in due] == [(rec, "pat@example.org", window)]
    doses = pg_db.run(source.dose_schedules())
    assert [(d.medication_name, d.reminder_time_1) for d in doses] == [("lisinopril", "08:00")]


def test_appointment_reminder_uses_the_booked_visit_date(pg_db):
    """A coordinator-booked date (scheduled_visits, #47) is the date the reminder is for, not the window start."""
    from app.data import portal_store
    from app.data.notifications_store import SqlNotificationSource
    from app.data.patient_accounts import SqlPatientAccounts

    with pg_db.sync.begin() as conn:
        pid = _patient(conn)
    pg_db.run(SqlPatientAccounts().link_patient_account("booked@example.org", str(pid)))
    window, booked = date.today() + timedelta(days=3), date.today() + timedelta(days=8)
    rec = _rec(pg_db, pid, start=window)
    pg_db.run(db.action_scheduling_recommendation(rec, "approved", "dr.patel"))
    pg_db.run(portal_store.schedule_visit(rec, booked, "coordinator"))
    source = SqlNotificationSource()
    assert pg_db.run(source.approved_appointments(window, window)) == []
    due = pg_db.run(source.approved_appointments(booked, booked))
    assert [(d.recommendation_id, d.visit_date, d.window_start) for d in due] == [(rec, booked, window)]


def test_password_reset_store(pg_db):
    from app.data.notifications_store import SqlResetStore
    from app.services.password_reset import ResetRecord

    store = SqlResetStore()
    now = datetime.now(UTC)
    username = "staff:" + LONG_EMAIL     # a qualified account id, up to 300 characters

    def add(token):
        rec = ResetRecord(id=str(uuid.uuid4()), username=username, email_ref="ref123456789", token_sha256=token,
                          created_at=now, expires_at=now + timedelta(minutes=30))
        pg_db.run(store.add(rec))
        return rec

    first, second = add("c" * 64), add("d" * 64)
    got = pg_db.run(store.get_by_hash("c" * 64))
    assert got.username == username and got.used_at is None and got.expires_at.tzinfo is not None
    assert pg_db.run(store.count_since("ref123456789", now - timedelta(minutes=1))) == 2
    assert pg_db.run(store.mark_used(first.id, now)) is True
    assert pg_db.run(store.mark_used(first.id, now)) is False
    assert pg_db.run(store.close_open(username, now)) == 1        # only the second was still open
    assert pg_db.run(store.get_by_hash(second.token_sha256)).used_at is not None
