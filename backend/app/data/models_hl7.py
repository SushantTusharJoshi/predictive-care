"""Provenance of encounters written from HL7 v2 ADT messages (NFR-4.5.2; parser in app/integrations/hl7_adt.py).

    hl7_adt_messages   one row per accepted message: the sender (MSH-3, MSH-4), its control ID (MSH-10), the event
                       (A01, A03 or A08), the visit number (PV1-19), the matched patient and the encounter it wrote or
                       updated, `source` ('hl7v2') and when it arrived. Never the message text.

New table only (create_all at init_db, or the CLI creates just this table); no existing table or column is changed.
The encounters table has no provenance column, so this table marks which encounter rows came from HL7, as sim_rows
does for the simulator. Two unique keys make ingestion idempotent: the same control ID from the same sender is stored
once, and a sender's visit has at most one HL7 admit, so an A08 or A03 finds exactly the encounter its A01 created.
"""
from __future__ import annotations

import uuid

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import UUID

from app.data.models_pg import Base

HL7_SOURCE = "hl7v2"


class Hl7AdtMessage(Base):
    __tablename__ = "hl7_adt_messages"
    message_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    sending_application = Column(String(180), nullable=False, server_default="")
    sending_facility = Column(String(180), nullable=False, server_default="")
    control_id = Column(String(199), nullable=False)
    event = Column(String(3), nullable=False)
    message_datetime = Column(DateTime)
    visit_number = Column(String(250), nullable=False)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    encounter_id = Column(UUID(as_uuid=True), ForeignKey("encounters.encounter_id", ondelete="CASCADE"),
                          nullable=False)
    source = Column(String(20), nullable=False, server_default=HL7_SOURCE)
    received_at = Column(DateTime, server_default=func.now())
    __table_args__ = (
        UniqueConstraint("sending_application", "sending_facility", "control_id", name="uq_hl7_adt_control_id"),
        Index("ux_hl7_adt_admit_visit", "sending_application", "sending_facility", "patient_id", "visit_number",
              unique=True,
              postgresql_where=text("event = 'A01'")),
        Index("ix_hl7_adt_encounter", "encounter_id"),
        CheckConstraint("event IN ('A01', 'A03', 'A08')", name="ck_hl7_adt_event"),
        CheckConstraint(f"source = '{HL7_SOURCE}'", name="ck_hl7_adt_source"),
    )
