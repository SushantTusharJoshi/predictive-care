"""Portal tables: refill_flags (pharmacist) and scheduled_visits (coordinator).

Kept out of models_pg.py so they land on their own. They use the same Base, so init_db() creates them once this
module is imported (app.data.portal_store does, and app.routers.portal imports that).
"""
from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID

from app.data.models_pg import Base


class RefillFlag(Base):
    """A pharmacist marks a refill problem on one medication for one patient. Recording only, no side effects."""
    __tablename__ = "refill_flags"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    medication_name = Column(String(200), nullable=False)
    issue = Column(String(30), nullable=False)
    note = Column(Text)
    flagged_by = Column(String(100), nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    resolved_at = Column(DateTime)
    __table_args__ = (Index("ix_refill_flags_patient", "patient_id"), Index("ix_refill_flags_open", "resolved_at"))


class ScheduledVisit(Base):
    """The visit date a coordinator booked for an approved recommendation. One row per recommendation."""
    __tablename__ = "scheduled_visits"
    recommendation_id = Column(UUID(as_uuid=True), ForeignKey("scheduling_recommendations.recommendation_id",
                                                              ondelete="CASCADE"), primary_key=True)
    visit_date = Column(Date, nullable=False)
    scheduled_by = Column(String(100), nullable=False)
    scheduled_at = Column(DateTime, server_default=func.now(), nullable=False)
