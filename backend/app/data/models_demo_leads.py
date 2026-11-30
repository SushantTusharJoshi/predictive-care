"""demo_leads: the email a visitor gave on the sign-in page to use a demo account, with their consent to follow-up.

One row per demo sign-in. The address is stored lower-case; the client address only as a salted SHA-256
(ip_hash), never in the clear. Rows older than 90 days are deleted (app.routers.demo_leads.purge_expired).
Uses the shared Base, so init_db() creates the table once this module is imported (app.routers.demo_leads does).
"""
from sqlalchemy import Boolean, Column, DateTime, Index, Integer, String, func

from app.data.models_pg import Base


class DemoLead(Base):
    __tablename__ = "demo_leads"
    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String(254), nullable=False)
    consent = Column(Boolean, nullable=False)
    consent_text_version = Column(String(20), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    ip_hash = Column(String(64), nullable=False)
    __table_args__ = (Index("ix_demo_leads_created_at", "created_at"),)
