"""approval_flags: an admin asks a physician to look again at one recommendation.

Kept out of models_pg.py so it can land on its own. It uses the same Base, so
init_db() creates it once this module is imported (app.services.oversight does).
A flag records the request only; it never changes the recommendation's status.
"""
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import UUID

from app.data.models_pg import Base


class ApprovalFlag(Base):
    __tablename__ = "approval_flags"
    id = Column(Integer, primary_key=True, autoincrement=True)
    recommendation_id = Column(UUID(as_uuid=True), ForeignKey("scheduling_recommendations.recommendation_id",
                                                              ondelete="CASCADE"), nullable=False)
    flagged_by = Column(String(254), nullable=False)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)
    resolved_at = Column(DateTime)
    __table_args__ = (Index("ix_approval_flags_rec", "recommendation_id"),
                      Index("ix_approval_flags_open", "resolved_at"))
