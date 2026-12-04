"""HL7 v2 ADT ingestion into the encounters table (NFR-4.5.2).

    cd backend
    HL7_ADT_ENABLED=true python -m app.integrations.hl7_adt messages.hl7    # one ACK per message on stdout

Reads ADT A01 (admit), A03 (discharge) and A08 (update) messages: the MSH, EVN, PID, PV1 and DG1 segments. The parser
is our own (no dependency): segments end in \\r (a \\n or \\r\\n file and MLLP framing are accepted too), fields,
repetitions, components and subcomponents use the separators the message declares in MSH-1 and MSH-2, and the escape
sequences (\\F\\ \\S\\ \\T\\ \\R\\ \\E\\, \\Xhh\\ and the formatting codes) are decoded.

What a message does (each one in its own transaction, answered with an ACK, MSA AA or AE):
    A01   a new encounter for the patient whose MRN is in PID-3: date from PV1-44 (else EVN-6), type from the patient
          class in PV1-2 (E er, I inpatient, O office_visit; any other class is refused), reason from DG1, attending
          doctor from PV1-7. The visit number (PV1-19) is required: it is how a later A03 or A08 finds the encounter.
    A03   sets the discharge disposition (PV1-36, else "discharged") on the encounter of that visit's HL7 admit.
    A08   updates the fields it carries on the encounter of that visit's HL7 admit; "" clears an optional field.
An A03 or A08 reaches only the admit of the same sender (MSH-3, MSH-4), patient and visit. One older (MSH-7) than a
message already applied to that encounter is stored as seen and changes nothing (AA, outcome stale).

Safety: only encounters an HL7 A01 created are ever updated; rows written any other way are never changed or deleted.
An unknown MRN gets AA and writes nothing (a feed carries every patient; only enrolled ones are kept). A visit with no
HL7 admit, a second A01 for the same visit, or a malformed message gets AE and writes nothing, so a resend can succeed
later. The same control ID from the same sender twice gets AA and writes once. Ingested rows are marked in
hl7_adt_messages (source 'hl7v2'). Logs and audit rows carry the control ID, event and outcome only, never message text.

Off unless HL7_ADT_ENABLED=true: an HL7 encounter is real data the features and the serving date read.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import sys
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

logger = logging.getLogger(__name__)

EVENTS = ("A01", "A03", "A08")
PATIENT_CLASSES = {"E": "er", "I": "inpatient", "O": "office_visit"}   # HL7 table 0004, the classes we map
MAX_MESSAGE_CHARS = 65_536
MAX_SEGMENTS = 200
RECEIVER = "PredictiveCare"
CLEAR = '""'   # HL7: an explicit null, "delete the stored value"


def ingestion_enabled() -> bool:
    return os.getenv("HL7_ADT_ENABLED", "").strip().lower() in ("1", "true", "yes")


class Hl7Error(ValueError):
    """A message that cannot be accepted. The text goes into MSA-3, so it never quotes message content."""


# ━━━ Parsing ━━━

@dataclass
class Message:
    field_sep: str
    component: str
    repetition: str
    escape: str
    subcomponent: str
    segments: list[list[str]] = field(default_factory=list)   # raw fields; index n is field n (MSH included)

    def all(self, name: str) -> list[list[str]]:
        return [s for s in self.segments if s[0] == name]

    def first(self, name: str) -> list[str] | None:
        found = self.all(name)
        return found[0] if found else None

    def raw(self, segment: list[str] | None, n: int) -> str:
        return segment[n] if segment is not None and n < len(segment) else ""

    def repetitions(self, segment: list[str] | None, n: int) -> list[str]:
        value = self.raw(segment, n)
        return value.split(self.repetition) if value else []

    def component_of(self, value: str, comp: int = 1, sub: int = 1) -> str:
        """Component `comp` (1-based), subcomponent `sub`, decoded. A value of exactly "" is kept as the null marker."""
        if value == CLEAR:
            return CLEAR
        parts = value.split(self.component)
        if comp > len(parts):
            return ""
        subs = parts[comp - 1].split(self.subcomponent)
        return self.unescape(subs[sub - 1]) if sub <= len(subs) else ""

    def get(self, name: str, n: int, comp: int = 1, sub: int = 1, rep: int = 0) -> str:
        reps = self.repetitions(self.first(name), n)
        return self.component_of(reps[rep], comp, sub).strip() if rep < len(reps) else ""

    def unescape(self, value: str) -> str:
        e = self.escape
        if not e or e not in value:
            return value
        simple = {"F": self.field_sep, "S": self.component, "T": self.subcomponent, "R": self.repetition, "E": e}
        out, i = [], 0
        while i < len(value):
            if value[i] != e:
                out.append(value[i])
                i += 1
                continue
            end = value.find(e, i + 1)
            if end == -1:   # an escape character with no closing one: keep it as text
                out.append(value[i:])
                break
            code = value[i + 1:end]
            if code in simple:
                out.append(simple[code])
            elif code[:1] == "X" and re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", code[1:]):
                out.append(bytes.fromhex(code[1:]).decode("utf-8", errors="replace"))
            elif code in (".br", ".sp") or code.startswith((".sp", ".in", ".ti")):
                out.append(" ")
            elif code in ("H", "N") or code.startswith((".", "C", "M", "Z")):
                pass   # highlighting, formatting and character set codes carry no text
            else:
                out.append(value[i:end + 1])
            i = end + 1
        return "".join(out)


def _segments(text: str) -> list[str]:
    text = text.replace("\x0b", "").replace("\x1c", "")   # MLLP start and end of block
    return [s for s in re.split(r"\r\n|\r|\n", text) if s.strip()]


def parse(text: str) -> Message:
    """One HL7 v2 message. Raises Hl7Error for anything that is not a well-formed message."""
    if not isinstance(text, str) or not text.strip():
        raise Hl7Error("Empty message")
    if len(text) > MAX_MESSAGE_CHARS:
        raise Hl7Error("Message too large")
    lines = _segments(text)
    if len(lines) > MAX_SEGMENTS:
        raise Hl7Error("Too many segments")
    head = lines[0]
    if not head.startswith("MSH") or len(head) < 8:
        raise Hl7Error("Message does not start with an MSH segment")
    sep = head[3]
    end = head.find(sep, 4)
    enc = head[4:end if end != -1 else len(head)]
    if sep.isalnum() or len(enc) < 4 or len(set(enc[:4] + sep)) != 5:
        raise Hl7Error("Invalid MSH encoding characters")
    msg = Message(field_sep=sep, component=enc[0], repetition=enc[1], escape=enc[2], subcomponent=enc[3])
    for i, line in enumerate(lines):
        name = line[:3]
        if not re.fullmatch(r"[A-Z][A-Z0-9]{2}", name) or (len(line) > 3 and line[3] != sep):
            raise Hl7Error("Malformed segment")
        if name == "MSH" and i:
            raise Hl7Error("More than one message")
        parts = line.split(sep)
        msg.segments.append([name, sep, *parts[1:]] if name == "MSH" else parts)
    return msg


def split_messages(text: str) -> list[str]:
    """Messages in a file or a batch: a new one starts at each MSH. Batch envelopes (FHS, BHS, BTS, FTS) are dropped."""
    out: list[list[str]] = []
    for line in _segments(text):
        if line[:3] in ("FHS", "BHS", "BTS", "FTS"):
            continue
        if line.startswith("MSH") or not out:
            out.append([])
        out[-1].append(line)
    return ["\r".join(m) for m in out]


# ━━━ What a message says ━━━

@dataclass
class AdtEvent:
    event: str
    control_id: str
    sending_application: str
    sending_facility: str
    message_datetime: datetime | None
    mrn: str
    visit_number: str
    fields: dict   # encounter columns this message sets: absent = no change, None = clear


def _ts(value: str, what: str) -> datetime | None:
    """HL7 TS/DTM with at least a day: YYYYMMDD[HH[MM[SS[.S]]]][+/-ZZZZ], read as written (the sender's local
    time)."""
    if not value:
        return None
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?(\d{2})?(?:\.\d{1,4})?(?:[+-]\d{4})?", value)
    if not m:
        raise Hl7Error(f"Invalid {what}")
    try:
        return datetime(*(int(g or 0) for g in m.groups()))
    except ValueError:
        raise Hl7Error(f"Invalid {what}") from None


def _admit_date(msg: Message, event: str) -> date | None:
    """PV1-44; an A01 without it falls back to EVN-6 (when the admit happened). Not for A08: there EVN-6 is when the
    update happened, not the admit."""
    stamp = _ts(msg.get("PV1", 44), "admit date (PV1-44)")
    if stamp is None and event == "A01":
        stamp = _ts(msg.get("EVN", 6), "event date (EVN-6)")
    if stamp is None:
        return None
    if stamp.date() > datetime.now(UTC).date() + timedelta(days=1):
        raise Hl7Error("Admit date is in the future")
    return stamp.date()


def _mrn(msg: Message) -> str:
    """PID-3: the identifier typed MR, else the first one with no type. Another type (SS, a payer ID) is never read
    as an MRN."""
    ids = [(msg.component_of(r, 1).strip(), msg.component_of(r, 5).strip().upper())
           for r in msg.repetitions(msg.first("PID"), 3)]
    ids = [(v, t) for v, t in ids if v and v != CLEAR]
    return ([v for v, t in ids if t == "MR"] or [v for v, t in ids if not t] or [""])[0]


def _reason(msg: Message) -> str:
    """The admitting diagnosis (DG1-6 A) or else the first DG1: its description (DG1-4), else the code's text, else
    the code."""
    dg1s = msg.all("DG1")
    if not dg1s:
        return ""
    dg1 = next((s for s in dg1s if msg.component_of(msg.raw(s, 6)).strip().upper() == "A"), dg1s[0])
    description = msg.component_of(msg.raw(dg1, 4)).strip()
    if description:
        return description
    code = msg.raw(dg1, 3).split(msg.repetition)[0] if msg.raw(dg1, 3) else ""
    return msg.component_of(code, 2).strip() or msg.component_of(code, 1).strip()


def _provider(msg: Message) -> str:
    """PV1-7 attending doctor (XCN): "given family", else the ID."""
    reps = msg.repetitions(msg.first("PV1"), 7)
    if not reps:
        return ""
    if reps[0] == CLEAR:
        return CLEAR
    name = " ".join(p for p in (msg.component_of(reps[0], 3).strip(), msg.component_of(reps[0], 2).strip()) if p)
    return name or msg.component_of(reps[0], 1).strip()


def _optional(fields: dict, column: str, value: str, limit: int) -> None:
    if value == CLEAR:
        fields[column] = None
    elif value:
        fields[column] = value[:limit]


def read_event(msg: Message) -> AdtEvent:
    """The parts of an ADT message this integration uses. Raises Hl7Error when a required part is missing."""
    msh = msg.first("MSH")
    if msg.get("MSH", 9, 1).upper() != "ADT":
        raise Hl7Error("Not an ADT message")
    event = (msg.get("MSH", 9, 2) or msg.get("EVN", 1)).upper()
    if event not in EVENTS:
        raise Hl7Error("Unsupported ADT event (A01, A03 and A08 are read)")
    control_id = msg.unescape(msg.raw(msh, 10)).strip()
    if not control_id:
        raise Hl7Error("Missing message control ID (MSH-10)")
    if len(control_id) > 199:
        raise Hl7Error("Message control ID too long")
    for name in ("PID", "PV1"):
        if msg.first(name) is None:
            raise Hl7Error(f"Missing {name} segment")
    mrn = _mrn(msg)
    if not mrn:
        raise Hl7Error("Missing patient identifier (PID-3)")
    visit = msg.get("PV1", 19)
    if not visit or visit == CLEAR:
        raise Hl7Error("Missing visit number (PV1-19)")
    fields: dict = {}
    when = _admit_date(msg, event)
    if when:
        fields["encounter_date"] = when
    patient_class = msg.get("PV1", 2).upper()
    if patient_class and patient_class != CLEAR:
        if patient_class not in PATIENT_CLASSES:
            raise Hl7Error("Unsupported patient class (PV1-2)")
        fields["encounter_type"] = PATIENT_CLASSES[patient_class]
    _optional(fields, "chief_complaint", _reason(msg), 200)
    _optional(fields, "provider", _provider(msg), 200)
    _optional(fields, "discharge_disposition", msg.get("PV1", 36), 100)
    if event == "A01":
        if "encounter_date" not in fields:
            raise Hl7Error("Missing admit date (PV1-44)")
        if "encounter_type" not in fields:
            raise Hl7Error("Missing patient class (PV1-2)")
    if event == "A03":
        fields = {"discharge_disposition": fields.get("discharge_disposition") or "discharged"}
    # keys are never cut short: a shortened ID could match another patient, visit or sender
    app, facility = msg.get("MSH", 3), msg.get("MSH", 4)
    if len(app) > 180 or len(facility) > 180 or len(visit) > 250:
        raise Hl7Error("Identifier too long")
    return AdtEvent(event=event, control_id=control_id, sending_application=app, sending_facility=facility,
                    message_datetime=_ts(msg.get("MSH", 7), "message time (MSH-7)"),
                    mrn=mrn, visit_number=visit, fields=fields)


# ━━━ ACK ━━━

@dataclass
class Result:
    code: str            # AA or AE
    text: str            # MSA-3, never message content
    control_id: str = ""
    event: str = ""
    outcome: str = ""    # created, updated, stale, duplicate, unknown_mrn, no_admit, already_admitted, malformed, error
    patient_id: str | None = None
    encounter_id: str | None = None
    ack: str = ""

    def as_dict(self) -> dict:
        return {"control_id": self.control_id, "event": self.event, "code": self.code, "text": self.text,
                "outcome": self.outcome, "ack": self.ack}


def _escape(value: str) -> str:
    """Escape a value for an outgoing field with the default encoding characters."""
    for ch, code in (("\\", "\\E\\"), ("|", "\\F\\"), ("^", "\\S\\"), ("&", "\\T\\"), ("~", "\\R\\")):
        value = value.replace(ch, code)
    return re.sub(r"[\r\n]", " ", value)


def build_ack(result: Result, msg: Message | None, now: datetime | None = None) -> str:
    """ACK^<event>^ACK with MSA-1 AA or AE and MSA-2 the original control ID, sent back to the sender."""
    now = now or datetime.now(UTC)
    to_app = msg.get("MSH", 3) if msg else ""
    to_facility = msg.get("MSH", 4) if msg else ""
    version = (msg.get("MSH", 12) if msg else "") or "2.5.1"
    processing = (msg.get("MSH", 11) if msg else "") or "P"
    msh = ["MSH", "^~\\&", RECEIVER, RECEIVER, _escape(to_app), _escape(to_facility), now.strftime("%Y%m%d%H%M%S"),
           "", f"ACK^{result.event}^ACK" if result.event else "ACK", uuid.uuid4().hex[:20], _escape(processing),
           _escape(version)]
    msa = ["MSA", result.code, _escape(result.control_id), _escape(result.text)]
    return "|".join(msh) + "\r" + "|".join(msa) + "\r"


# ━━━ Writing ━━━

def _log(result: Result) -> None:
    logger.info("hl7 adt control_id=%r event=%s code=%s outcome=%s", result.control_id[:64], result.event or "-",
                result.code, result.outcome)


async def _apply(ev: AdtEvent) -> Result:
    """Write one parsed event in its own transaction."""
    from sqlalchemy import func, select

    from app.data.database_pg import get_session
    from app.data.models_hl7 import Hl7AdtMessage
    from app.data.models_pg import Encounter, Patient

    base = {"control_id": ev.control_id, "event": ev.event}
    async with get_session() as session:
        seen = (await session.execute(select(Hl7AdtMessage.encounter_id).where(
            Hl7AdtMessage.sending_application == ev.sending_application,
            Hl7AdtMessage.sending_facility == ev.sending_facility,
            Hl7AdtMessage.control_id == ev.control_id))).first()
        if seen:
            return Result("AA", "Duplicate: already processed", outcome="duplicate", encounter_id=str(seen[0]),
                          **base)
        pid = (await session.execute(select(Patient.patient_id).where(Patient.mrn == ev.mrn.upper()))).scalar()
        if pid is None:   # a feed carries every patient; only enrolled ones are kept, so this is not an error
            return Result("AA", "Not stored: no patient with this identifier", outcome="unknown_mrn", **base)
        # a visit number belongs to its sender: another sender's A08 or A03 never reaches this admit
        admit = (await session.execute(select(Hl7AdtMessage.encounter_id).where(
            Hl7AdtMessage.sending_application == ev.sending_application,
            Hl7AdtMessage.sending_facility == ev.sending_facility,
            Hl7AdtMessage.patient_id == pid, Hl7AdtMessage.visit_number == ev.visit_number,
            Hl7AdtMessage.event == "A01"))).scalar()
        if ev.event == "A01":
            if admit is not None:
                return Result("AE", "Visit already admitted: send A08 to update it", outcome="already_admitted",
                              patient_id=str(pid), **base)
            row = Encounter(patient_id=pid, **ev.fields)
            session.add(row)
            await session.flush()
            encounter_id, outcome = row.encounter_id, "created"
        else:
            if admit is None:
                return Result("AE", "No HL7 admit for this visit", outcome="no_admit", patient_id=str(pid), **base)
            newest = (await session.execute(select(func.max(Hl7AdtMessage.message_datetime)).where(
                Hl7AdtMessage.encounter_id == admit))).scalar()
            if ev.message_datetime and newest and ev.message_datetime < newest:
                outcome = "stale"   # an older message arriving late never overwrites a newer one; stored as seen
            else:
                row = (await session.execute(select(Encounter).where(Encounter.encounter_id == admit))).scalar_one()
                for column, value in ev.fields.items():
                    setattr(row, column, value)
                outcome = "updated"
            encounter_id = admit
        session.add(Hl7AdtMessage(sending_application=ev.sending_application, sending_facility=ev.sending_facility,
                                  control_id=ev.control_id, event=ev.event, message_datetime=ev.message_datetime,
                                  visit_number=ev.visit_number, patient_id=pid, encounter_id=encounter_id))
        await session.flush()
    text = "Not applied: a newer message for this visit was already applied" if outcome == "stale" else "Accepted"
    return Result("AA", text, outcome=outcome, patient_id=str(pid), encounter_id=str(encounter_id), **base)


def _header_only(text: str) -> Message | None:
    try:
        return parse(_segments(text)[0])
    except (Hl7Error, IndexError, TypeError, AttributeError):
        return None


async def ingest_one(text: str) -> Result:
    """Parse, write and answer one message. Never raises; never logs the message."""
    from sqlalchemy.exc import IntegrityError

    msg = None
    try:
        msg = parse(text)
        ev = read_event(msg)
    except Hl7Error as e:
        if msg is None:   # the error was past the MSH: answer with its control ID and sender if the MSH reads
            msg = _header_only(text)
        control = ""
        if msg is not None:
            control = msg.unescape(msg.raw(msg.first("MSH"), 10)).strip()[:199]
        result = Result("AE", str(e), control_id=control, event=(msg.get("MSH", 9, 2).upper()[:3] if msg else ""),
                        outcome="malformed")
    else:
        try:
            result = await _apply(ev)
        except IntegrityError:
            # a concurrent copy of this message (or of this visit's admit) won the unique key: read it again
            try:
                result = await _apply(ev)
            except Exception as e:
                logger.warning("hl7 adt write failed error=%s", type(e).__name__)
                result = Result("AE", "Processing error", control_id=ev.control_id, event=ev.event, outcome="error")
        except Exception as e:   # the exception text could quote patient data: log its type only
            logger.warning("hl7 adt write failed error=%s", type(e).__name__)
            result = Result("AE", "Processing error", control_id=ev.control_id, event=ev.event, outcome="error")
    result.ack = build_ack(result, msg)
    _log(result)
    return result


async def ingest_many(texts: list[str], user: dict, ip: str = "") -> list[Result]:
    """Each message in turn, with one audit row per message (control ID, event, outcome, encounter; no content)."""
    from app.data.database_pg import log_audit

    results = []
    for text in texts:
        result = await ingest_one(text)
        try:
            await log_audit(user["username"], user["role"], "hl7_adt_ingest", "ops/hl7/adt",
                            patient_id=result.patient_id, ip=ip,
                            details={"control_id": result.control_id[:64], "event": result.event,
                                     "code": result.code, "outcome": result.outcome,
                                     "encounter_id": result.encounter_id})
        except Exception as e:
            logger.warning("hl7 adt audit write failed error=%s", type(e).__name__)
        results.append(result)
    return results


# ━━━ CLI ━━━

CLI_USER = {"username": "hl7-cli", "role": "machine", "name": "HL7 ADT file import", "demo": False}


async def _run_file(path: str) -> list[Result]:
    from app.data.database_pg import close_db, get_async_engine
    from app.data.models_hl7 import Hl7AdtMessage

    async with get_async_engine().begin() as conn:   # this table only; the API creates it too at startup
        await conn.run_sync(lambda c: Hl7AdtMessage.__table__.create(c, checkfirst=True))
    try:
        with open(path, encoding="utf-8", errors="replace", newline="") as f:
            return await ingest_many(split_messages(f.read()), CLI_USER)
    finally:
        await close_db()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingest HL7 v2 ADT A01/A03/A08 messages from a file (DATABASE_URL).")
    parser.add_argument("file", help="file of HL7 messages (\\r, \\n or MLLP separated); batch envelopes are allowed")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    if not ingestion_enabled():
        print("HL7 ADT ingestion is off: set HL7_ADT_ENABLED=true", file=sys.stderr)
        return 2
    results = asyncio.run(_run_file(args.file))
    for r in results:
        sys.stdout.write(r.ack.replace("\r", "\n") + "\n")
    errors = sum(r.code != "AA" for r in results)
    print(f"{len(results)} messages, {len(results) - errors} accepted, {errors} errors", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
