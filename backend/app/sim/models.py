"""Tables of the simulated clinic (app.sim.clinic). New tables only, created by create_all at init_db or by the
simulator itself; no existing table or column is changed.

    sim_days             the ledger: one row per simulated day (the day, the first simulated day `origin`, the seed,
                         the drift settings and the row counts it wrote). A day in the ledger is never simulated again.
    sim_rows             provenance for rows the simulator added to existing tables (adherence_events, encounters,
                         vitals, pharmacy_refills), which have no provenance column: one row per simulated row id,
                         for days written before the seeded-ids form. New days add nothing here; their rows are
                         recomputed from the ledger's seed (app.sim.provenance).
    appointment_history  booked visits and whether the patient came (attended or missed); an attended visit names the
                         encounter it produced. `source` is 'simulated' for every row the simulator writes.
    wearable_daily       a simulated wearables feed: daily steps, resting heart rate and sleep hours. `source` is
                         'simulated'. Not a model feature.
    sdoh_events          new social risk factors the simulator gives a patient over time (the slow SDOH shift).
                         patients.n_sdoh_risks is never updated (add-only), so these rows are the record of it.
"""
from __future__ import annotations

from sqlalchemy import JSON, CheckConstraint, Column, Date, DateTime, Float, ForeignKey, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID

from app.data.models_pg import Base

SIMULATED = "simulated"
_SOURCE_CHECK = "source IN ('simulated', 'recorded')"


class SimDay(Base):
    __tablename__ = "sim_days"
    day = Column(Date, primary_key=True)
    origin = Column(Date, nullable=False)
    seed = Column(Integer, nullable=False)
    config = Column(JSON, nullable=False)
    counts = Column(JSON, nullable=False)
    created_at = Column(DateTime, server_default=func.now())


class SimRow(Base):
    __tablename__ = "sim_rows"
    row_id = Column(UUID(as_uuid=True), primary_key=True)
    table_name = Column(String(40), nullable=False)
    sim_day = Column(Date, nullable=False)
    __table_args__ = (Index("ix_sim_rows_table_day", "table_name", "sim_day"),)


class AppointmentHistory(Base):
    __tablename__ = "appointment_history"
    appointment_id = Column(UUID(as_uuid=True), primary_key=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    appointment_date = Column(Date, nullable=False)
    visit_type = Column(String(50), nullable=False)
    status = Column(String(20), nullable=False)
    encounter_id = Column(UUID(as_uuid=True))
    source = Column(String(20), nullable=False, server_default=SIMULATED)
    __table_args__ = (Index("ix_appointment_history_patient_date", "patient_id", "appointment_date"),
                      CheckConstraint("status IN ('attended', 'missed')", name="ck_appointment_history_status"),
                      CheckConstraint(_SOURCE_CHECK, name="ck_appointment_history_source"))


class WearableDaily(Base):
    __tablename__ = "wearable_daily"
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), primary_key=True)
    day = Column(Date, primary_key=True)
    steps = Column(Integer, nullable=False)
    resting_hr = Column(Integer, nullable=False)
    sleep_hours = Column(Float, nullable=False)
    source = Column(String(20), nullable=False, server_default=SIMULATED)
    __table_args__ = (CheckConstraint(_SOURCE_CHECK, name="ck_wearable_daily_source"),)


class SdohEvent(Base):
    __tablename__ = "sdoh_events"
    event_id = Column(UUID(as_uuid=True), primary_key=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    event_date = Column(Date, nullable=False)
    factor = Column(String(50), nullable=False)
    source = Column(String(20), nullable=False, server_default=SIMULATED)
    __table_args__ = (Index("ix_sdoh_events_patient", "patient_id"),
                      CheckConstraint(_SOURCE_CHECK, name="ck_sdoh_events_source"))


SIM_TABLES = (SimDay.__table__, SimRow.__table__, AppointmentHistory.__table__, WearableDaily.__table__,
              SdohEvent.__table__)
# Existing tables the simulator adds rows to; app.sim.provenance tells their simulated rows apart
EXISTING_TABLES = {"adherence_events": "event_id", "encounters": "encounter_id", "vitals": "vital_id",
                   "pharmacy_refills": "refill_id"}


def ensure_schema(engine) -> None:
    """Create the simulator's tables when they are missing (create_all with checkfirst; nothing else is touched)."""
    Base.metadata.create_all(engine, tables=list(SIM_TABLES), checkfirst=True)
