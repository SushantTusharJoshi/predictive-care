"""patient_prescriptions: a prescription a patient uploaded, waiting for a pharmacist (or physician) to decide.

Only what the reader read is kept: the fields, the label, the confidence and the review flag. The image itself is
never stored (no column holds bytes). On confirm, medication_id points at the medications row it created.
Uses the shared Base, so init_db() creates the table once this module is imported (app.data.patient_rx_store does).
"""
from sqlalchemy import JSON, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID

from app.data.models_pg import Base


class PatientPrescription(Base):
    __tablename__ = "patient_prescriptions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    fields = Column(JSON, nullable=False)
    label = Column(String(30), nullable=False)
    confidence = Column(Float, nullable=False)
    needs_review = Column(Boolean, nullable=False, default=False)
    status = Column(String(20), nullable=False, default="pending")   # pending, confirmed, rejected
    reject_reason = Column(String(500))
    medication_id = Column(UUID(as_uuid=True), ForeignKey("medications.medication_id", ondelete="SET NULL"))
    uploaded_by = Column(String(254), nullable=False)
    decided_by = Column(String(254))
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    decided_at = Column(DateTime)
    __table_args__ = (Index("ix_patient_prescriptions_patient", "patient_id"),
                      Index("ix_patient_prescriptions_status", "status"))
