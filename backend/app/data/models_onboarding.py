"""email_verifications (one row per emailed sign-up link) and signup_visits (a self-reported upcoming visit).

Only the sha256 of the token is stored. Defined on the shared Base, so importing this
module before init_db() makes Base.metadata.create_all create the table, the same way
the tables in models_pg are created.
"""
import uuid

from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.dialects.postgresql import UUID

from app.data.models_pg import Base


class EmailVerification(Base):
    __tablename__ = "email_verifications"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(254), nullable=False)
    token_sha256 = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True))

    __table_args__ = (Index("ix_email_verifications_email_created", "email", "created_at"),)


class SignupVisit(Base):
    """The upcoming visit a person entered at sign-up (optional). Shown in the portal and to the care team
    next to the coordinator-booked visits; never a model input."""
    __tablename__ = "signup_visits"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    visit_type = Column(String(30), nullable=False)
    visit_date = Column(Date, nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (Index("ix_signup_visits_patient", "patient_id"),)
