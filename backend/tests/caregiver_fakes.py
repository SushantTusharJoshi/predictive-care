"""In-memory CaregiverStore (app/services/caregivers.py) for the caregiver tests on the mocked database."""
from dataclasses import replace

from app.services.caregivers import AccountExists


class InMemoryCaregiverStore:
    def __init__(self, first_names: dict | None = None, other_logins: set | None = None,
                 demo_patients: dict | None = None):
        self.links: dict = {}
        self.accounts: dict = {}
        self.first_names = first_names or {}
        self.other_logins = other_logins or set()
        self.demo_patients = demo_patients or {}   # demo patient login -> patient_id

    async def add(self, record):
        self.links[record.id] = replace(record)

    async def get(self, link_id):
        r = self.links.get(link_id)
        return replace(r) if r else None

    async def get_by_hash(self, token_sha256):
        return next((replace(r) for r in self.links.values() if r.token_sha256 == token_sha256), None)

    async def for_patient(self, patient_id):
        return sorted((replace(r) for r in self.links.values() if r.patient_id == patient_id),
                      key=lambda r: r.created_at, reverse=True)

    async def recent(self, limit):
        rows = sorted(self.links.values(), key=lambda r: r.created_at, reverse=True)[:limit]
        return [replace(r, mrn=f"PC-{r.patient_id[-7:]}") for r in rows]

    def _active(self, r):
        return r.accepted_at is not None and r.revoked_at is None

    async def active_patients(self, caregiver):
        return [{"link_id": r.id, "patient_id": r.patient_id, "first_name": self.first_names.get(r.patient_id)}
                for r in self.links.values() if r.caregiver_username == caregiver and self._active(r)]

    async def is_linked(self, caregiver, patient_id):
        return any(r.caregiver_username == caregiver and r.patient_id == patient_id and self._active(r)
                   for r in self.links.values())

    def _open(self, r, now):
        return r.revoked_at is None and (r.accepted_at is not None or r.expires_at > now)

    async def open_count(self, patient_id, now):
        return sum(1 for r in self.links.values() if r.patient_id == patient_id and self._open(r, now))

    async def has_open(self, patient_id, email, now):
        return any(r.patient_id == patient_id and r.email == email and self._open(r, now)
                   for r in self.links.values())

    async def other_login_exists(self, email):
        return email.lower() in self.other_logins

    async def account(self, username):
        a = self.accounts.get(username)
        return {"username": username, "password_hash": a["password_hash"]} if a else None

    async def accept(self, link_id, at, username, new_password_hash):
        r = self.links.get(link_id)
        if r is None or r.accepted_at is not None or r.revoked_at is not None or r.expires_at <= at:
            return False
        if new_password_hash is not None:
            if username in self.accounts:
                raise AccountExists()
            self.accounts[username] = {"password_hash": new_password_hash, "token_version": 0}
        r.accepted_at, r.caregiver_username = at, username
        return True

    async def revoke(self, link_id, at, by_role, patient_id=None, caregiver=None):
        r = self.links.get(link_id)
        if r is None or r.revoked_at is not None or (patient_id is not None and r.patient_id != patient_id):
            return None
        if caregiver is not None and (r.caregiver_username != caregiver or r.accepted_at is None):
            return None
        r.revoked_at, r.revoked_by_role = at, by_role
        return replace(r)

    async def ensure_demo_link(self, caregiver, patient_username, now):
        from app.services.caregivers import LinkRecord

        if any(r.caregiver_username == caregiver for r in self.links.values()):
            return
        pid = self.demo_patients.get(patient_username)
        if pid is None:
            return
        rid = f"demo-{caregiver}"
        self.links[rid] = LinkRecord(id=rid, patient_id=pid, email=f"{caregiver}@example.test", token_sha256="x" * 64,
                                     invited_by=patient_username, created_at=now, expires_at=now, accepted_at=now,
                                     caregiver_username=caregiver)

    def lookup_login(self, username):
        """For auth.set_caregiver_lookup: the sync login lookup."""
        address = (username or "").strip().lower()
        a = self.accounts.get(address)
        if not a:
            return None
        return {"username": address, "password_hash": a["password_hash"], "name": "Caregiver",
                "token_version": a["token_version"]}
