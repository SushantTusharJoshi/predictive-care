"""Which rows of the existing tables (adherence_events, encounters, vitals, pharmacy_refills) the simulator wrote.

Two forms, and the ledger (sim_days.config "provenance") says which one each day used:

    rows        one sim_rows row per simulated row id. Days written before the compact form; a ledger row with no
                "provenance" key is this form. Read as before, never rewritten.
    seeded-ids  nothing per row. A simulated row's id is draws.row_ids(seed, stream, day, key, extra): a hash of the
                day's seed, the table's stream, the day and the patient (for a refill the patient and the
                medication, for a dose report also the medication's position j). The ledger already holds the
                seed and the day, and the row holds the patient, the medication and its date (always the
                simulated day), so the id is recomputed and compared. A row whose id is not that hash, such as
                an app-recorded visit on a simulated day, is not simulated.

    is_simulated(conn, table, row_id)   one row
    simulated_ids(conn, table)          every simulated row id of a table, both forms
    simulated_among(conn, table, ids)   which of these rows (a page of them), both forms
"""
from __future__ import annotations

import json
import uuid
from datetime import date

import numpy as np
import pandas as pd
from sqlalchemy import text

from app.sim import draws

FORM_ROWS = "rows"
FORM_SEEDED = "seeded-ids"

ID_COLUMN = {"adherence_events": "event_id", "encounters": "encounter_id", "vitals": "vital_id",
             "pharmacy_refills": "refill_id"}
DATE_COLUMN = {"adherence_events": "event_date", "encounters": "encounter_date", "vitals": "vital_date",
               "pharmacy_refills": "refill_date"}
STREAM = draws.ID_STREAM


def day_form(config) -> str:
    cfg = config if isinstance(config, dict) else json.loads(config or "{}")
    return cfg.get("provenance", FORM_ROWS)


def _seeded_days(conn, on: date | None = None) -> list[tuple[date, int]]:
    """(day, seed) of every seeded-ids day in the ledger (or only `on`)."""
    if conn.execute(text("SELECT to_regclass('sim_days')")).scalar() is None:
        return []
    rows = conn.execute(text("SELECT day, seed, config FROM sim_days" + (" WHERE day = :d" if on else "")
                             + " ORDER BY day"), {"d": on} if on else {}).all()
    out = []
    for day, seed, config in rows:
        if day_form(config) != FORM_SEEDED:
            continue
        cfg = config if isinstance(config, dict) else json.loads(config)
        if cfg.get("id_scheme", draws.ID_SCHEME) != draws.ID_SCHEME:
            raise ValueError(f"sim_days {day} uses id_scheme {cfg.get('id_scheme')}; this code recomputes only "
                             f"id_scheme {draws.ID_SCHEME}, so it cannot tell that day's simulated rows apart")
        out.append((day, seed))
    return out


def _matches(seed: int, table: str, day: date, frame: pd.DataFrame) -> np.ndarray:
    """True where a row's id is the id the simulator gives that row on `day`."""
    if frame.empty:
        return np.zeros(0, dtype=bool)
    keys = draws.patient_keys(frame["patient_id"].tolist())
    if table == "pharmacy_refills":
        from app.sim.clinic import _name_key
        keys = keys ^ np.array([_name_key(m) if m is not None else np.uint64(0) for m in frame["medication_name"]],
                               dtype=np.uint64)
    ids = [uuid.UUID(str(v)) for v in frame["row_id"]]
    if table != "adherence_events":
        return np.array([a == b for a, b in zip(ids, draws.row_ids(seed, STREAM[table], day, keys), strict=True)])
    # j is the medication's position in the patient's list, so it stays below the most distinct medications any
    # patient has on that day (each simulated report names one of them, all on the day)
    found = np.zeros(len(frame), dtype=bool)
    for j in range(int(frame.groupby("patient_id")["medication_name"].nunique(dropna=False).max())):
        found |= np.array([a == b for a, b in zip(ids, draws.row_ids(seed, STREAM[table], day, keys, j),
                                                  strict=True)])
    return found


def _rows_on(conn, table: str, day: date, row_id=None) -> pd.DataFrame:
    med = "medication_name" if table in ("adherence_events", "pharmacy_refills") else "NULL AS medication_name"
    where = f"{DATE_COLUMN[table]} = :d"
    if row_id is not None:   # the row and the same patient's other rows that day (the bound on j)
        where += f" AND patient_id = (SELECT patient_id FROM {table} WHERE {ID_COLUMN[table]} = CAST(:r AS uuid))"
    return pd.read_sql(text(f"SELECT {ID_COLUMN[table]}::text AS row_id, patient_id::text AS patient_id, {med} "
                            f"FROM {table} WHERE {where}"), conn, params={"d": day, "r": str(row_id)})


def simulated_on(conn, table: str, day: date, seed: int) -> set[uuid.UUID]:
    """The simulated row ids of a seeded-ids day in a table."""
    frame = _rows_on(conn, table, day)
    return {uuid.UUID(v) for v in frame["row_id"][_matches(seed, table, day, frame)]}


def _check(table: str) -> None:
    if table not in ID_COLUMN:
        raise ValueError(f"{table} is not one of {sorted(ID_COLUMN)}")


def simulated_ids(conn, table: str) -> set[uuid.UUID]:
    """Every simulated row id of an existing table: sim_rows for rows-form days, recomputed for seeded-ids days."""
    _check(table)
    out: set[uuid.UUID] = set()
    if conn.execute(text("SELECT to_regclass('sim_rows')")).scalar() is not None:
        out |= {uuid.UUID(str(v)) for v in conn.execute(
            text("SELECT row_id FROM sim_rows WHERE table_name = :t"), {"t": table}).scalars()}
    for day, seed in _seeded_days(conn):
        out |= simulated_on(conn, table, day, seed)
    return out


def is_simulated(conn, table: str, row_id) -> bool:
    """Whether the row `row_id` of an existing table was written by the simulator."""
    _check(table)
    if conn.execute(text("SELECT to_regclass('sim_rows')")).scalar() is not None and conn.execute(
            text("SELECT 1 FROM sim_rows WHERE row_id = CAST(:r AS uuid) AND table_name = :t"),
            {"r": str(row_id), "t": table}).first():
        return True
    day = conn.execute(text(f"SELECT {DATE_COLUMN[table]} FROM {table} WHERE {ID_COLUMN[table]} = CAST(:r AS uuid)"),
                       {"r": str(row_id)}).scalar()
    seeded = _seeded_days(conn, on=day) if day else []
    if not seeded:
        return False
    frame = _rows_on(conn, table, day, row_id)
    hit = frame["row_id"][_matches(seeded[0][1], table, day, frame)]
    return uuid.UUID(str(row_id)) in {uuid.UUID(v) for v in hit}


def simulated_among(conn, table: str, row_ids) -> set[uuid.UUID]:
    """Which of `row_ids` (rows of an existing table) the simulator wrote, both forms: for a page of rows, such as a
    patient record's latest encounters. Reads the ledger, sim_rows for these ids only, and only the same patients'
    rows on these rows' seeded-ids days (every report of a patient that day is needed for the bound on j)."""
    _check(table)
    wanted = {uuid.UUID(str(r)) for r in row_ids}
    if not wanted:
        return set()
    ids = sorted(wanted)
    out: set[uuid.UUID] = set()
    if conn.execute(text("SELECT to_regclass('sim_rows')")).scalar() is not None:
        out |= {uuid.UUID(str(v)) for v in conn.execute(
            text("SELECT row_id FROM sim_rows WHERE table_name = :t AND row_id = ANY(:ids)"),
            {"t": table, "ids": ids}).scalars()}
    seeds = dict(_seeded_days(conn))
    if not seeds:
        return out
    id_col, day_col = ID_COLUMN[table], DATE_COLUMN[table]
    pairs = conn.execute(text(f"SELECT DISTINCT patient_id, {day_col} FROM {table} WHERE {id_col} = ANY(:ids)"),
                         {"ids": ids}).all()
    days = sorted({d for _, d in pairs if d in seeds})
    if not days:
        return out
    patients = sorted({p for p, d in pairs if d in seeds})
    med = "medication_name" if table in ("adherence_events", "pharmacy_refills") else "NULL"
    rows = conn.execute(text(f"SELECT {id_col}::text, patient_id::text, {med}, {day_col} FROM {table} "
                             f"WHERE patient_id = ANY(:pids) AND {day_col} = ANY(:days)"),
                        {"pids": patients, "days": days}).all()
    frame = pd.DataFrame(rows, columns=["row_id", "patient_id", "medication_name", "day"])
    for day, part in frame.groupby("day"):
        part = part.reset_index(drop=True)
        hit = part["row_id"][_matches(seeds[day], table, day, part)]
        out |= {uuid.UUID(v) for v in hit} & wanted
    return out
