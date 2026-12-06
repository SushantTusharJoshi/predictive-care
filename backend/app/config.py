"""Centralized configuration via environment variables."""
from functools import lru_cache

from pydantic import ConfigDict, Field, PrivateAttr, model_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = ConfigDict(env_file=".env", env_file_encoding="utf-8", protected_namespaces=("settings_",))

    # No password in code: set DATABASE_URL / DATABASE_URL_SYNC in .env or the host's variables
    database_url: str = "postgresql+asyncpg://pc_user@localhost:5432/predictive_care"
    database_url_sync: str = "postgresql://pc_user@localhost:5432/predictive_care"
    # Connection pools, one per engine (see README "Database connections"). The async engine serves API requests;
    # the sync engine serves login lookups, training, drift and the scripts. At startup init_db() reads
    # SHOW max_connections and caps both overflows if the four values plus the reserve would not fit.
    db_pool_size: int = Field(20, ge=1)
    db_max_overflow: int = Field(10, ge=0)
    db_sync_pool_size: int = Field(5, ge=1)
    db_sync_max_overflow: int = Field(5, ge=0)
    # Connections left free for everything else: Postgres's own reserved slots, psql, a script run in the service
    db_connection_reserve: int = Field(10, ge=0)
    jwt_secret: str = "dev-secret-change-in-prod"
    jwt_algorithm: str = "HS256"
    jwt_expire_hours: int = 24
    groq_api_key: str = ""
    # Optional openFDA key for the drug label interaction check (app/services/fda_labels.py); empty = no-key limits
    openfda_api_key: str = ""
    frontend_url: str = "http://localhost:3000"
    environment: str = "development"
    # Railway sets RAILWAY_ENVIRONMENT_NAME on every deploy. When ENVIRONMENT is not declared, a Railway "production"
    # environment counts as production, so the production guards hold even if ENVIRONMENT was forgotten.
    railway_environment_name: str = ""
    # Demo accounts (password = username). Unset means on everywhere except production.
    demo_logins: bool | None = None
    # Demo accounts act with their full role on the synthetic demo; true makes them view-only for actions.
    demo_read_only: bool = False
    # Demo accounts that keep their full role (comma-separated). Every other demo account is view-only for actions.
    # Admin is listed but holds no approve or override permission, so caregivers are the ones who act.
    demo_full_role: str = ("admin,physician,dr.patel,nurse,rn.williams,coordinator,pharmacist,ph.chen,"
                           "patient1,patient2,patient3,caregiver1")
    # JSON object: {"username": {"password_hash": "<bcrypt>", "role": "admin", "name": "..."}}
    auth_users: str = ""
    log_level: str = "info"
    rate_limit_per_minute: int = 60
    # Where request counts live. memory:// is per process; a redis://, memcached:// or mongodb:// URI shares them
    # across processes (its client package must be installed). See app/services/rate_limit.py.
    rate_limit_storage_uri: str = "memory://"
    # Proxies in front of the app whose X-Forwarded-For entries are trusted. 0 = key on the peer address only.
    rate_limit_trusted_proxies: int = Field(0, ge=0)
    model_dir: str = "data/models"
    # Pin a model version (models-<version>.pkl); empty = the one named in current.json
    model_version: str = ""
    # Machine token for /ops/drift and /ops/retrain (Authorization: Bearer). Unset = those routes return 503.
    ops_token: str = ""
    # Fernet key that encrypts staff TOTP secrets at rest (app/services/mfa.py). Unset = MFA enrolment is refused.
    mfa_encryption_key: str = Field("", repr=False)
    # FR-3.2.4: a patient "Yes" below this adherence trust score is stored as unverified (not taken) until a
    # clinician confirms it (app/services/reminders.py)
    trust_unverified_threshold: float = Field(0.6, ge=0, le=1)
    # FR-3.2.3 and FR-3.2.4, asymmetric evidence: on, a "No" or a missed dose still counts against adherence at
    # once, but a "Yes" counts as taken in the trust score's rates only when a refill, a pill-box record or a
    # clinician's confirmation backs it, and a high-trust Yes is no longer marked clinician_verified on the score
    # alone (app/services/trust_score.py, app/services/reminders.py). Off (the default) keeps everything as before.
    trust_yes_requires_backing: bool = False
    # FR-3.2.3 device signal: on, Yes days in the last 90 days with wearable activity (wearable_daily) add at most 0.05
    # to the trust score, never lower it (app/services/trust_device.py). Off (the default) changes nothing.
    trust_device_signal: bool = False
    # FR-3.1.5 candidate: on, /predict and the patient record add `next_conditions` (the top 3 new condition groups
    # in the next 12 months) from next-conditions.pkl in model_dir (app/ml/next_conditions.py), for the full clinical
    # view only. Off (the default) leaves both unchanged.
    next_conditions_enabled: bool = False
    # sha256 of that next-conditions.pkl; the file is loaded only when its hash matches (empty = never loaded)
    next_conditions_sha256: str = ""
    # FR-3.1.1 / FR-3.1.3: on, training (python -m app.ml.train and the weekly retrain) also trains care_need_7d,
    # care_need_14d, er_visit_7d and er_visit_14d (app/ml/horizons.py) through the same selection, calibration,
    # threshold, interval and promotion gate as the live targets; /predict, the risk card and the nightly batch scores
    # then show them. Alerts, drift, follow-up suggestions, overrides, ratings and the patient list keep the three
    # live targets. Off (the default) trains and serves exactly as before.
    train_horizon_targets: bool = False
    # FR-3.1.4 / NFR-4.2.2: on, training (python -m app.ml.train and the weekly retrain, Postgres only) fits every
    # model on the 33 servable inputs (app.ml.train.SERVING_INPUT_COLS: the 17 live ones plus the 16 candidate
    # history, missed-appointment and trend inputs), which serving already computes whenever a served model reads one.
    # The promotion gate scores the current model on its own inputs. Off (the default) trains on the 17 as before.
    train_serving_inputs: bool = False
    # NFR-4.1.3: on, every target's candidates also include the stacked meta-learner (app.ml.train.fit_stacked: a
    # logistic regression on the logistic, XGBoost and LightGBM log-odds, weighted by 5-fold out-of-fold fits on the
    # training slice). Selection is unchanged (best calibration-slice ROC-AUC, a tie to the simpler model), so it is
    # served only when it wins. Training takes about six times as long per target. Off (the default): four candidates.
    train_stacked_candidate: bool = False
    # Newest N patients in the live drift sample
    drift_max_patients: int = 20000
    # Size of the Postgres volume in MB; /ops/drift reports database + WAL as a share of it
    db_volume_limit_mb: int = 5000
    # Accepted but not read by any code: auditing cannot be turned off. Kept so existing .env files still load.
    hipaa_audit_enabled: bool = True
    # Refused patient-data requests (401, 403, 404, 422 and other 4xx) written one row each per identity per
    # minute; past it they are counted in one aggregated row. See app/data/audit_store.py.
    audit_refusal_budget_per_minute: int = Field(30, ge=1)
    # Accepted but not read by any code: a session lasts as long as its JWT (jwt_expire_hours).
    session_timeout_minutes: int = 30

    _environment_declared: bool = PrivateAttr(default=False)

    @model_validator(mode="after")
    def _production_on_railway(self):
        self._environment_declared = "environment" in self.model_fields_set
        if not self._environment_declared and self.railway_environment_name.strip().lower() == "production":
            self.environment = "production"
        return self

    @property
    def environment_declared(self) -> bool:
        """ENVIRONMENT was set (variable or .env); otherwise environment is a default or inferred from Railway."""
        return self._environment_declared


@lru_cache
def get_settings() -> Settings:
    return Settings()
