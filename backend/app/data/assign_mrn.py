"""Give every existing patient a unique medical record number, "PC-0000001" (PC-R1). Creates no patient data.

    cd backend
    python -m app.data.assign_mrn --dry-run    # report how many patients would get an MRN, write nothing
    python -m app.data.assign_mrn              # assign (DATABASE_URL_SYNC); also runs at API startup

Patients without an MRN are numbered after the highest MRN already in use, in a stable order: created_at (empty
first), then patient_id. MRNs already assigned are never changed, so a second run writes nothing. The internal
UUID stays the primary key; the MRN is the identifier people see, and the only one the admin sees.

On Postgres this step also adds the column if it is missing, a unique index, a sequence default for new rows
(POST /patients, ingest) and NOT NULL, all idempotent and under an advisory lock so two API workers starting
together cannot number the same patients twice.
"""
from __future__ import annotations

import argparse
import logging
import re
import uuid

from sqlalchemy import bindparam, inspect, select, text

from app.data.models_pg import Patient

logger = logging.getLogger(__name__)

PREFIX, WIDTH = "PC-", 7
MRN_PATTERN = re.compile(r"^PC-\d{7}$", re.IGNORECASE)
LOCK_KEY = 20261128
CHUNK = 5000


def format_mrn(n: int) -> str:
    return f"{PREFIX}{n:0{WIDTH}d}"


def is_mrn(value: str) -> bool:
    return bool(MRN_PATTERN.match(value or ""))


def number_patients(rows: list[tuple], start: int) -> dict[str, str]:
    """patient_id -> MRN for rows of (patient_id, created_at), numbered from start + 1 in stable order."""
    norm = [(str(uuid.UUID(str(pid))), created) for pid, created in rows]
    ordered = sorted(norm, key=lambda r: (r[1] is not None, r[1] or 0, r[0]))
    return {pid: format_mrn(start + i) for i, (pid, _) in enumerate(ordered, start=1)}


def _ensure_column(conn) -> None:
    if "mrn" not in {c["name"] for c in inspect(conn).get_columns("patients")}:
        conn.execute(text("ALTER TABLE patients ADD COLUMN mrn VARCHAR(20)"))
    conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ux_patients_mrn ON patients (mrn)"))


def assign_mrns(conn, dry_run: bool = False) -> dict:
    """Run on a sync connection inside a transaction (engine.begin(), or AsyncConnection.run_sync)."""
    postgres = conn.dialect.name == "postgresql"
    if postgres:
        conn.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": LOCK_KEY})
    _ensure_column(conn)
    p = Patient.__table__.c
    used = [m for (m,) in conn.execute(select(p.mrn).where(p.mrn.is_not(None))) if is_mrn(m)]
    start = max((int(m[len(PREFIX):]) for m in used), default=0)
    todo = list(conn.execute(select(p.patient_id, p.created_at).where(p.mrn.is_(None))))
    mrns = number_patients(todo, start)
    summary = {"assigned": len(mrns), "already_had_mrn": len(used),
               "next_mrn": format_mrn(start + len(mrns) + 1), "dry_run": dry_run}
    if dry_run:
        return summary
    if mrns:
        # plain SQL, so the ORM's updated_at default does not touch the rows: only mrn changes
        stmt = text("UPDATE patients SET mrn = :new_mrn WHERE patient_id = :pid AND mrn IS NULL").bindparams(
            bindparam("pid", type_=p.patient_id.type))
        rows = [{"pid": uuid.UUID(pid), "new_mrn": m} for pid, m in mrns.items()]
        for i in range(0, len(rows), CHUNK):
            conn.execute(stmt, rows[i:i + CHUNK])
    if postgres:
        last = start + len(mrns)
        conn.execute(text("CREATE SEQUENCE IF NOT EXISTS patient_mrn_seq"))
        conn.execute(text("SELECT setval('patient_mrn_seq', :n, :called)"), {"n": max(last, 1), "called": last > 0})
        conn.execute(text("ALTER TABLE patients ALTER COLUMN mrn SET DEFAULT "
                          f"('{PREFIX}' || LPAD(nextval('patient_mrn_seq')::text, {WIDTH}, '0'))"))
        conn.execute(text("ALTER TABLE patients ALTER COLUMN mrn SET NOT NULL"))
    return summary


def main(argv=None, engine=None) -> dict:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true", help="report what would change, write nothing")
    args = ap.parse_args(argv)
    if engine is None:
        from app.data.database_pg import get_sync_engine
        engine = get_sync_engine()
    with engine.begin() as conn:
        summary = assign_mrns(conn, dry_run=args.dry_run)
    logger.info("assign_mrn: %s", summary)
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    print(main())
