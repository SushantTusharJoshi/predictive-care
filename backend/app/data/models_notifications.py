"""Tables for password reset and patient email notifications.

    password_resets           one row per emailed reset link; only the sha256 of the token is stored
    notification_log          one row per reminder sent; UNIQUE (kind, ref_id, window_key) makes sends idempotent
    notification_preferences  per-patient opt-in/out; a missing row means the defaults
                              (appointment emails on, dose emails off)

Defined on the shared Base, so importing this module before init_db() makes create_all create
the tables (app.routers.password_reset and app.routers.notifications_ops import it).
"""
import uuid

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID

from app.data.models_pg import Base


class PasswordReset(Base):
    __tablename__ = "password_resets"
    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # qualified account id, "staff:<username>" or "patient:<username>" (app.services.password_reset)
    username = Column(String(300), nullable=False)
    token_sha256 = Column(String(64), nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True))
    # sha256 prefix of the requested address, for the per-email rate limit (no address stored)
    email_ref = Column(String(12), nullable=False)

    __table_args__ = (Index("ix_password_resets_email_ref_created", "email_ref", "created_at"),
                      Index("ix_password_resets_username", "username"))


class NotificationLog(Base):
    __tablename__ = "notification_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String(30), nullable=False)          # appointment | dose
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    ref_id = Column(String(100), nullable=False)       # recommendation_id, or medication_id:slot
    # the send window (visit date for an appointment, the local date for a dose); WINDOW is reserved in SQL
    window_key = Column(String(40), nullable=False)
    sent_at = Column(DateTime(timezone=True), nullable=False)
    provider_message_id = Column(String(255))

    __table_args__ = (UniqueConstraint("kind", "ref_id", "window_key", name="uq_notification_log_kind_ref_window"),
                      Index("ix_notification_log_sent_at", "sent_at"))


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"),
                        primary_key=True)
    appointment_emails = Column(Boolean, nullable=False, default=True, server_default=text("true"))
    dose_emails = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
