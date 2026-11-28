"""Put every existing patient on a care team and map the demo patient logins (PC-R1). Creates no patient data.

    cd backend
    python -m app.data.assign_care_teams --dry-run    # report what would change, write nothing
    python -m app.data.assign_care_teams              # write care_team and patient_accounts (DATABASE_URL_SYNC)

Each patient gets one physician, one nurse, one coordinator and the shared pharmacist, chosen from the demo staff
accounts by a seeded hash of the patient_id, so the same patient always lands with the same staff. Patients,
medications and every clinical row are only read, never changed.

The demo patient logins (patient1, patient2, patient3) map to patients with at least one active medication, picked
in seeded hash order. Once a login is mapped it keeps its patient on later runs, as long as that patient exists.
Each gets a synthetic email on the reserved .test domain (patient1@example.test), stored lowercased and not
marked verified. MRNs are assigned first (app.data.assign_mrn), so every patient has one.

Idempotent: a second run computes the same rows and writes nothing. Only rows for the demo staff accounts and the
demo patient logins are managed here; rows for real staff (AUTH_USERS) added by hand are never touched.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import uuid

from sqlalchemy import delete, insert, select

from app.data.models_pg import CareTeam, Medication, Patient, PatientAccount

logger = logging.getLogger(__name__)

SEED = "predictivecare-care-team-v1"

# Demo staff per care-team role. Order matters only for the hash bucket, so never reorder: append instead.
DEMO_STAFF = {
    "physician": ("physician", "dr.patel"),
    "nurse": ("nurse", "rn.williams"),
    "coordinator": ("coordinator",),
    "pharmacist": ("pharmacist", "ph.chen"),
}
DEMO_PATIENT_LOGINS = ("patient1", "patient2", "patient3")
DEMO_EMAIL_DOMAIN = "example.test"   # reserved by RFC 2606: never a real mailbox
CHUNK = 5000


def _bucket(*parts: str) -> int:
    return int(hashlib.sha256(":".join((SEED, *parts)).encode()).hexdigest()[:16], 16)


def team_for(patient_id: str) -> list[tuple[str, str]]:
    """(staff_username, role) for one patient: one account per care-team role, by seeded hash."""
    pid = str(patient_id)
    return [(staff[_bucket(role, pid) % len(staff)], role) for role, staff in DEMO_STAFF.items()]


def pick_patient_accounts(candidates: list[str], existing: dict[str, str] | None = None,
                          known_patients: set[str] | None = None) -> dict[str, str]:
    """username -> patient_id for the demo patient logins.

    A login keeps its existing patient while that patient is still known; free logins take the next candidates
    in seeded hash order, never a patient another login already holds.
    """
    existing = dict(existing or {})
    known = set(candidates) if known_patients is None else known_patients
    out = {u: p for u, p in existing.items() if u in DEMO_PATIENT_LOGINS and p in known}
    # Patients held by any other account (email sign-ups included) are never handed to a demo login.
    taken = set(out.values()) | {p for u, p in existing.items() if u not in DEMO_PATIENT_LOGINS}
    queue = sorted((c for c in set(candidates) if c not in taken), key=lambda c: (_bucket("account", c), c))
    for username in DEMO_PATIENT_LOGINS:
        if username not in out and queue:
            out[username] = queue.pop(0)
    return out


def demo_email(username: str) -> str:
    return f"{username}@{DEMO_EMAIL_DOMAIN}".lower()


def _demo_staff() -> set[str]:
    return {u for staff in DEMO_STAFF.values() for u in staff}


def main(argv=None, engine=None) -> dict:
    """CLI entry point. Returns a summary dict; tests call it on a throwaway database."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="report what would change, write nothing")
    args = ap.parse_args(argv)
    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    CareTeam.__table__.create(engine, checkfirst=True)
    PatientAccount.__table__.create(engine, checkfirst=True)

    with engine.begin() as conn:
        from app.data.assign_mrn import assign_mrns
        mrn_summary = assign_mrns(conn, dry_run=args.dry_run)
        patients = [str(r[0]) for r in conn.execute(select(Patient.patient_id))]
        on_meds = [str(r[0]) for r in conn.execute(
            select(Medication.patient_id).where(Medication.active.is_(True)).distinct())]
        demo_staff = _demo_staff()
        have = {(str(p), u, r) for p, u, r in conn.execute(
            select(CareTeam.patient_id, CareTeam.staff_username, CareTeam.role)) if u in demo_staff}
        want = {(p, u, r) for p in patients for u, r in team_for(p)}
        stale, missing = have - want, want - have

        before = {u: (str(p), e) for u, p, e in conn.execute(
            select(PatientAccount.username, PatientAccount.patient_id, PatientAccount.email))}
        accounts = pick_patient_accounts(on_meds, {u: p for u, (p, _) in before.items()}, set(patients))
        account_changes = {u: p for u, p in accounts.items() if before.get(u) != (p, demo_email(u))}

        summary = {"patients": len(patients), "care_team_rows": len(want), "inserted": len(missing),
                   "deleted": len(stale), "patient_accounts": accounts, "accounts_changed": len(account_changes),
                   "mrns_assigned": mrn_summary["assigned"], "dry_run": args.dry_run}
        if not args.dry_run:
            for p, u, _ in stale:
                conn.execute(delete(CareTeam).where(CareTeam.patient_id == uuid.UUID(p),
                                                    CareTeam.staff_username == u))
            rows = [{"patient_id": uuid.UUID(p), "staff_username": u, "role": r} for p, u, r in sorted(missing)]
            for start in range(0, len(rows), CHUNK):
                conn.execute(insert(CareTeam), rows[start:start + CHUNK])
            for u, p in account_changes.items():
                conn.execute(delete(PatientAccount).where(PatientAccount.username == u))
                conn.execute(insert(PatientAccount), [{"username": u, "patient_id": uuid.UUID(p),
                                                       "email": demo_email(u)}])
    logger.info("assign_care_teams: %s patients, %s rows %s, %s removed, accounts %s", summary["patients"],
                summary["inserted"], "would be added" if args.dry_run else "added", summary["deleted"], accounts)
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(main())
