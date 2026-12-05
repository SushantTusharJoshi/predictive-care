"""SQLAlchemy ORM models for PredictiveCare v3.1 PostgreSQL schema.
Includes: PharmacyRefill, TrustScore, ReminderLog, SchedulingRecommendation,
HitlAction — all required by the requirements spec.
"""
import uuid

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class Patient(Base):
    __tablename__ = "patients"
    patient_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # PC-R1: human-readable medical record number, "PC-0000001". Assigned by app.data.assign_mrn in a stable
    # order; on Postgres that step also makes it NOT NULL with a sequence default for new rows.
    mrn = Column(String(20), unique=True)
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    date_of_birth = Column(Date)
    age = Column(Integer)
    gender = Column(String(20))
    race = Column(String(50))
    ethnicity = Column(String(50))
    address_city = Column(String(100))
    address_state = Column(String(50))
    address_zip = Column(String(20))
    insurance_type = Column(String(50))
    bmi = Column(Float)
    smoker = Column(Boolean, default=False)
    n_sdoh_risks = Column(Integer, default=0)
    sdoh_risk_factors = Column(JSON, default=[])
    adherence_archetype = Column(String(30))
    # Email sign-up: 'signup' rows are real people who registered themselves; everything else is 'synthetic'.
    # Training, drift, the recommendation seed and the outcome rearrangement read synthetic rows only.
    # Both columns are added to an older table by app.data.patient_accounts.ensure_schema.
    source = Column(String(20), nullable=False, server_default="synthetic")
    phone = Column(String(20))
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    diagnoses = relationship("Diagnosis", back_populates="patient", lazy="selectin")
    medications = relationship("Medication", back_populates="patient", lazy="selectin")
    adherence_events = relationship("AdherenceEvent", back_populates="patient", lazy="noload")
    lab_results = relationship("LabResult", back_populates="patient", lazy="noload")
    vitals = relationship("Vital", back_populates="patient", lazy="noload")
    encounters = relationship("Encounter", back_populates="patient", lazy="noload")
    pharmacy_refills = relationship("PharmacyRefill", back_populates="patient", lazy="noload")
    trust_scores = relationship("TrustScore", back_populates="patient", lazy="noload")
    reminder_logs = relationship("ReminderLog", back_populates="patient", lazy="noload")

    __table_args__ = (
        Index("ix_patients_name", "last_name", "first_name"),
        Index("ix_patients_archetype", "adherence_archetype"),
        Index("ix_patients_age", "age"),
    )


class Diagnosis(Base):
    __tablename__ = "diagnoses"
    diagnosis_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    condition = Column(String(200), nullable=False)
    icd10_code = Column(String(20))
    severity = Column(String(20))
    status = Column(String(20), default="active")
    onset_date = Column(Date)
    resolved_date = Column(Date)
    patient = relationship("Patient", back_populates="diagnoses")
    __table_args__ = (Index("ix_diagnoses_patient", "patient_id"), Index("ix_diagnoses_condition", "condition"))


class Medication(Base):
    __tablename__ = "medications"
    medication_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    medication_name = Column(String(200), nullable=False)
    rxnorm_code = Column(String(20))
    dosage = Column(String(100))
    frequency = Column(String(50))
    route = Column(String(50))
    start_date = Column(Date)
    end_date = Column(Date)
    active = Column(Boolean, default=True)
    reminder_time_1 = Column(String(10))
    reminder_time_2 = Column(String(10))
    patient = relationship("Patient", back_populates="medications")
    __table_args__ = (Index("ix_medications_patient", "patient_id"), Index("ix_medications_active", "active"))


class AdherenceEvent(Base):
    __tablename__ = "adherence_events"
    event_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    medication_id = Column(UUID(as_uuid=True), ForeignKey("medications.medication_id", ondelete="CASCADE"))
    medication_name = Column(String(200))
    event_date = Column(Date, nullable=False)
    taken = Column(Boolean, nullable=False)
    taken_time = Column(String(10))
    reminder_15min_sent = Column(Boolean, default=False)
    reminder_5min_sent = Column(Boolean, default=False)
    missed_alert_sent = Column(Boolean, default=False)
    patient_response = Column(String(20))  # YES/NO/SNOOZE/NO_RESPONSE
    response_latency_min = Column(Float)
    source = Column(String(50))
    system_confidence = Column(Float)
    clinician_verified = Column(Boolean, default=False)
    # FR-3.2.2: the patient's optional free text for a "No"; added to an older table by database_pg.init_db
    reason_if_no = Column(Text)
    patient = relationship("Patient", back_populates="adherence_events")
    __table_args__ = (Index("ix_adherence_patient_date", "patient_id", "event_date"), Index("ix_adherence_medication", "medication_name"))


class PharmacyRefill(Base):
    __tablename__ = "pharmacy_refills"
    refill_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    medication_id = Column(UUID(as_uuid=True), ForeignKey("medications.medication_id", ondelete="CASCADE"))
    medication_name = Column(String(200))
    refill_date = Column(Date, nullable=False)
    supply_days = Column(Integer)
    expected_gap_days = Column(Integer)
    actual_gap_days = Column(Integer)
    pharmacy_name = Column(String(200))
    patient = relationship("Patient", back_populates="pharmacy_refills")
    __table_args__ = (Index("ix_refills_patient", "patient_id"), Index("ix_refills_date", "refill_date"))


class TrustScore(Base):
    __tablename__ = "trust_scores"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    medication_name = Column(String(200), nullable=False)
    score = Column(Float, nullable=False)
    classification = Column(String(30))
    components = Column(JSON)
    computed_at = Column(DateTime, server_default=func.now())
    patient = relationship("Patient", back_populates="trust_scores")
    __table_args__ = (Index("ix_trust_patient_med", "patient_id", "medication_name"),)


class ClaimReliabilityState(Base):
    """Per-patient state of the claim reliability model (app/services/claim_reliability.py). Derived only:
    a full replay of adherence_events, pharmacy_refills and encounters rebuilds it, so it is safe to drop."""
    __tablename__ = "claim_reliability_state"
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), primary_key=True)
    state = Column(JSON, nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class ReminderLog(Base):
    __tablename__ = "reminder_logs"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    medication_name = Column(String(200))
    reminder_type = Column(String(30))
    scheduled_time = Column(String(10))
    sent_at = Column(DateTime, server_default=func.now())
    channel = Column(String(30))
    acknowledged = Column(Boolean, default=False)
    acknowledged_at = Column(DateTime)
    patient = relationship("Patient", back_populates="reminder_logs")
    __table_args__ = (Index("ix_reminder_patient", "patient_id"),)


class LabResult(Base):
    __tablename__ = "lab_results"
    lab_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    test_name = Column(String(200), nullable=False)
    loinc_code = Column(String(20))
    value = Column(Float)
    unit = Column(String(50))
    reference_low = Column(Float)
    reference_high = Column(Float)
    flag = Column(String(20))
    lab_date = Column(Date, nullable=False)
    patient = relationship("Patient", back_populates="lab_results")
    __table_args__ = (Index("ix_labs_patient_date", "patient_id", "lab_date"), Index("ix_labs_test", "test_name"))


class Vital(Base):
    __tablename__ = "vitals"
    vital_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    vital_date = Column(Date, nullable=False)
    systolic_bp = Column(Integer)
    diastolic_bp = Column(Integer)
    heart_rate = Column(Integer)
    temperature = Column(Float)
    spo2 = Column(Float)
    weight_lbs = Column(Float)
    height_inches = Column(Float)
    patient = relationship("Patient", back_populates="vitals")
    __table_args__ = (Index("ix_vitals_patient_date", "patient_id", "vital_date"),)


class Encounter(Base):
    __tablename__ = "encounters"
    encounter_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    encounter_date = Column(Date, nullable=False)
    encounter_type = Column(String(50))
    chief_complaint = Column(String(200))
    provider = Column(String(200))
    discharge_disposition = Column(String(100))
    patient = relationship("Patient", back_populates="encounters")
    __table_args__ = (Index("ix_encounters_patient_date", "patient_id", "encounter_date"), Index("ix_encounters_type", "encounter_type"))


class SchedulingRecommendation(Base):
    __tablename__ = "scheduling_recommendations"
    recommendation_id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), nullable=False)
    prediction_type = Column(String(50))
    predicted_probability = Column(Float)
    recommended_visit_type = Column(String(50))
    recommended_window_start = Column(Date)
    recommended_window_end = Column(Date)
    status = Column(String(20), default="pending")
    actioned_by = Column(String(254))
    actioned_at = Column(DateTime)
    modification_reason = Column(Text)
    # PC-F5: reject and modify carry a category with the free text; the admin sees the category only
    reason_category = Column(String(30))
    # FR-3.3.2: specialty from the patient's diagnoses when it was created (app.services.specialty); null for none
    recommended_specialty = Column(String(40))
    created_at = Column(DateTime, server_default=func.now())
    __table_args__ = (Index("ix_sched_patient", "patient_id"), Index("ix_sched_status", "status"))


class HitlAction(Base):
    __tablename__ = "hitl_actions"
    id = Column(Integer, primary_key=True, autoincrement=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"))
    clinician_username = Column(String(254), nullable=False)
    action_type = Column(String(50))
    prediction_type = Column(String(50))
    original_value = Column(Float)
    overridden_value = Column(Float)
    reason = Column(Text)
    feedback_rating = Column(String(20))
    # FR-3.4.3: the served model version when a rating was saved (app.ml.ratings); null for older rows
    model_version = Column(String(64))
    created_at = Column(DateTime, server_default=func.now())
    __table_args__ = (Index("ix_hitl_clinician", "clinician_username"), Index("ix_hitl_patient", "patient_id"))


class AuditLog(Base):
    __tablename__ = "audit_log"
    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, server_default=func.now(), nullable=False)
    username = Column(String(254))
    role = Column(String(50))
    action = Column(String(100), nullable=False)
    resource = Column(String(200))
    resource_type = Column(String(50))
    patient_id_accessed = Column(String(50))
    details = Column(JSON)
    ip_address = Column(String(50))
    user_agent = Column(String(500))
    # How many requests this row stands for: 1 for a per-request row; N for an aggregated row (app/data/audit_store.py)
    event_count = Column(Integer, nullable=False, default=1, server_default=text("1"))
    # Set only on aggregated rows: sha256 of (kind, identity, method, route template, outcome, minute)
    aggregate_key = Column(String(64))
    __table_args__ = (Index("ix_audit_timestamp", "timestamp"), Index("ix_audit_user", "username"), Index("ix_audit_patient", "patient_id_accessed"),
                      Index("ux_audit_aggregate_key", "aggregate_key", unique=True,
                            postgresql_where=text("aggregate_key IS NOT NULL")))


class AuditRefusalBudget(Base):
    """Refused patient-data requests per identity per minute, counted atomically (app/data/audit_store.py).

    The identity is stored as a sha256, so no username, email or address is kept here. Rows older than a few
    minutes are deleted as new windows start.
    """
    __tablename__ = "audit_refusal_budget"
    window_start = Column(DateTime, primary_key=True)
    identity_hash = Column(String(64), primary_key=True)
    used = Column(Integer, nullable=False)


class CareTeam(Base):
    """Which staff account is on which patient's care team (PC-R1). Filled by app.data.assign_care_teams.

    One row per (patient, staff account). Physicians, nurses and coordinators only see patients they have a
    row for; the pharmacist row is informational, since pharmacy access is shared across all patients.
    """
    __tablename__ = "care_team"
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"), primary_key=True)
    staff_username = Column(String(254), primary_key=True)
    role = Column(String(30), nullable=False)
    assigned_at = Column(DateTime, server_default=func.now())
    __table_args__ = (Index("ix_care_team_staff", "staff_username"),)


class PatientAccount(Base):
    """A patient login mapped to exactly one patient record (PC-R1).

    email is contact data, stored lowercased; email_verified_at stays empty until an onboarding flow verifies it.
    password_hash (bcrypt) is set only for email sign-up accounts, whose username is the verified email
    (app/data/patient_accounts.py); demo patient logins have none.
    """
    __tablename__ = "patient_accounts"
    username = Column(String(254), primary_key=True)
    patient_id = Column(UUID(as_uuid=True), ForeignKey("patients.patient_id", ondelete="CASCADE"),
                        nullable=False, unique=True)
    email = Column(String(254), unique=True)
    email_verified_at = Column(DateTime)
    password_hash = Column(String(255))
    # A password reset increments it; a token carrying an older version is refused (app.services.auth)
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime, server_default=func.now())
    __table_args__ = (CheckConstraint("email = lower(email)", name="ck_patient_accounts_email_lower"),)


class ModelMetadata(Base):
    __tablename__ = "model_metadata"
    id = Column(Integer, primary_key=True, autoincrement=True)
    model_name = Column(String(100), nullable=False)
    version = Column(String(50), nullable=False)
    trained_at = Column(DateTime, server_default=func.now())
    metrics = Column(JSON)
    feature_columns = Column(JSON)
    n_training_samples = Column(Integer)
    file_path = Column(String(500))
    is_active = Column(Boolean, default=True)
    __table_args__ = (Index("ix_model_active", "model_name", "is_active"),)
