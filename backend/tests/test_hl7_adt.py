"""HL7 v2 ADT parsing, ACKs and the route's access rules (NFR-4.5.2), without a database.

The writes (idempotency, unknown MRN, existing rows unchanged) run on a real Postgres in tests/test_hl7_adt_pg.py.
"""
import asyncio
import logging
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

import app.services.auth as auth
from app.integrations import hl7_adt
from app.integrations.hl7_adt import Hl7Error, Result, build_ack, parse, read_event, split_messages
from tests.conftest import auth_header, login
from tests.hl7_samples import adt

OPS_TOKEN = "hl7-test-ops-token"


# ━━━ parsing each event ━━━

def test_a01_admit_is_read():
    ev = read_event(parse(adt("A01")))
    assert (ev.event, ev.control_id, ev.mrn, ev.visit_number) == ("A01", "MSG0001", "PC-0000001", "V1001")
    assert (ev.sending_application, ev.sending_facility) == ("EPIC", "HOSP")
    assert ev.fields == {"encounter_date": date(2026, 11, 28), "encounter_type": "er",
                         "chief_complaint": "Chest pain", "provider": "Ana Rivera"}


def test_a03_discharge_sets_only_the_disposition():
    ev = read_event(parse(adt("A03", control_id="MSG0002", disposition="01")))
    assert ev.event == "A03"
    assert ev.fields == {"discharge_disposition": "01"}
    # no PV1-36: the encounter is still marked discharged
    assert read_event(parse(adt("A03", disposition=""))).fields == {"discharge_disposition": "discharged"}


def test_a08_update_carries_what_it_sends_and_clears_on_double_quotes():
    ev = read_event(parse(adt("A08", patient_class="I", dg1="DG1|1||J18.9^Pneumonia^I10|||A", attending='""')))
    assert ev.event == "A08"
    assert ev.fields == {"encounter_date": date(2026, 11, 28), "encounter_type": "inpatient",
                         "chief_complaint": "Pneumonia", "provider": None}


def test_a08_without_an_admit_date_does_not_move_the_encounter_to_the_update_time():
    ev = read_event(parse(adt("A08", admit="", evn_when="202612011200")))
    assert "encounter_date" not in ev.fields


def test_a01_without_pv1_44_uses_evn_6():
    assert read_event(parse(adt("A01", admit="", evn_when="202611270900"))).fields["encounter_date"] == date(2026, 11, 27)


def test_patient_classes_map_to_encounter_types():
    assert read_event(parse(adt(patient_class="O"))).fields["encounter_type"] == "office_visit"
    with pytest.raises(Hl7Error, match="patient class"):
        read_event(parse(adt(patient_class="P")))


# ━━━ the wire format ━━━

def test_escape_sequences_are_decoded():
    dg1 = r"DG1|1||X^Pain \T\ swelling \F\ left \S\ arm\.br\note \X4E\|||A"
    msg = parse(adt(dg1=dg1))
    assert read_event(msg).fields["chief_complaint"] == "Pain & swelling | left ^ arm note N"
    assert msg.unescape(r"a\E\b\R\c\H\d\N\e") == "a\\b~cde"


def test_custom_encoding_characters_are_honoured():
    text = adt().replace("|", "#")
    ev = read_event(parse(text))
    assert ev.mrn == "PC-0000001" and ev.fields["encounter_type"] == "er"


def test_repeated_identifiers_prefer_the_mr_type():
    text = adt().replace("PC-0000001^^^HOSP^MR~998877^^^STATE^SS", "998877^^^STATE^SS~PC-0000001^^^HOSP^MR")
    assert read_event(parse(text)).mrn == "PC-0000001"
    untyped = adt().replace("PC-0000001^^^HOSP^MR~998877^^^STATE^SS", "998877^^^STATE^SS~PC-0000002")
    assert read_event(parse(untyped)).mrn == "PC-0000002"


@pytest.mark.parametrize("sep", ["\r", "\n", "\r\n"])
def test_segment_separators(sep):
    assert read_event(parse(adt(sep=sep))).visit_number == "V1001"


def test_mllp_framing_and_batches_split_into_messages():
    framed = "\x0b" + adt(control_id="A") + "\x1c\r"
    batch = "FHS|^~\\&\rBHS|^~\\&\r" + adt(control_id="B") + adt(control_id="C") + "BTS|2\rFTS|1\r"
    assert [read_event(parse(m)).control_id for m in split_messages(framed + batch)] == ["A", "B", "C"]


@pytest.mark.parametrize("text, reason", [
    ("", "Empty"),
    ("PID|1||PC-0000001", "MSH"),
    (adt().replace("ADT^A01^ADT_A01", "ORU^R01"), "Not an ADT"),
    (adt().replace("ADT^A01^ADT_A01", "ADT^A04"), "Unsupported ADT event"),
    (adt(control_id=""), "control ID"),
    (adt(visit=""), "visit number"),
    (adt(mrn=""), "patient identifier"),
    (adt(admit="", evn_when=""), "admit date"),
    (adt(admit="2026-11-28"), "Invalid admit date"),
    (adt(admit="20991231"), "future"),
    (adt().replace("PV1|", "PV1-"), "Malformed segment"),
    (adt() + adt(control_id="X"), "More than one message"),
    ("MSH|^~\\&|A|B|C|D|2026||ADT^A01|1|P|2.5\rEVN|A01", "Missing PID"),
    (adt(visit="V" * 251), "Identifier too long"),
])
def test_malformed_messages_are_refused(text, reason):
    with pytest.raises(Hl7Error, match=reason):
        read_event(parse(text))


# ━━━ ACKs ━━━

def test_ack_names_the_original_control_id():
    msg = parse(adt(control_id="CTRL\\F\\9"))
    assert read_event(msg).control_id == "CTRL|9"
    ack = build_ack(Result("AA", "Accepted", control_id="CTRL|9", event="A01"), msg)
    msh, msa = ack.strip("\r").split("\r")
    assert msh.startswith("MSH|^~\\&|PredictiveCare|PredictiveCare|EPIC|HOSP|")
    assert msh.split("|")[8] == "ACK^A01^ACK" and msh.split("|")[11] == "2.5.1"
    assert msa == "MSA|AA|CTRL\\F\\9|Accepted"


def test_a_malformed_message_gets_an_ae_ack_and_touches_no_database(caplog):
    caplog.set_level(logging.INFO, logger="app.integrations.hl7_adt")
    with patch.object(hl7_adt, "_apply", new=AsyncMock()) as apply:
        result = asyncio.run(hl7_adt.ingest_one(adt(visit="")))
    apply.assert_not_awaited()
    assert (result.code, result.outcome, result.control_id) == ("AE", "malformed", "MSG0001")
    assert "\rMSA|AE|MSG0001|Missing visit number (PV1-19)\r" in result.ack
    assert "Diaz" not in caplog.text and "control_id='MSG0001'" in caplog.text


def test_an_error_past_the_msh_still_names_the_control_id():
    result = asyncio.run(hl7_adt.ingest_one(adt().replace("PV1|", "PV1-")))
    assert "\rMSA|AE|MSG0001|Malformed segment\r" in result.ack and "|EPIC|HOSP|" in result.ack


def test_garbage_gets_an_ae_ack_with_no_control_id():
    result = asyncio.run(hl7_adt.ingest_one("not hl7 at all"))
    assert result.code == "AE" and "\rMSA|AE||" in result.ack


def test_a_write_error_is_an_ae_and_its_text_is_not_logged(caplog):
    caplog.set_level(logging.INFO, logger="app.integrations.hl7_adt")
    with patch.object(hl7_adt, "_apply", new=AsyncMock(side_effect=RuntimeError("Diaz PC-0000001"))):
        result = asyncio.run(hl7_adt.ingest_one(adt()))
    assert (result.code, result.outcome) == ("AE", "error")
    assert "Diaz" not in caplog.text and "RuntimeError" in caplog.text


# ━━━ the route: who may call it ━━━

@pytest.fixture()
def enabled(monkeypatch):
    monkeypatch.setenv("HL7_ADT_ENABLED", "true")
    monkeypatch.setattr(auth.settings, "ops_token", OPS_TOKEN)


@pytest.fixture()
def fake_ingest():
    async def fake(messages, user, ip=""):
        return [Result("AA", "Accepted", control_id=str(i), event="A01", outcome="created", ack="MSH|x\r")
                for i, _ in enumerate(messages)]
    with patch.object(hl7_adt, "ingest_many", side_effect=fake) as m:
        yield m


def _post(client, headers=None, body=None):
    return client.post("/ops/hl7/adt", headers=headers or {}, json=body or {"messages": [adt()]})


def test_off_unless_enabled(client, monkeypatch, fake_ingest):
    monkeypatch.delenv("HL7_ADT_ENABLED", raising=False)
    monkeypatch.setattr(auth.settings, "ops_token", OPS_TOKEN)
    assert _post(client, auth_header(OPS_TOKEN)).status_code == 503
    fake_ingest.assert_not_called()


def test_the_ops_token_may_ingest(client, enabled, fake_ingest):
    resp = _post(client, auth_header(OPS_TOKEN), {"messages": [adt(), adt(control_id="2")]})
    assert resp.status_code == 200
    assert resp.json()["accepted"] == 2 and resp.json()["errors"] == 0
    assert fake_ingest.call_args.args[1]["username"] == "ops-token"


def test_a_real_admin_may_ingest(client, enabled, fake_ingest):
    token = auth.create_token({"username": "it.admin", "role": "admin", "name": "IT Admin"})
    assert _post(client, auth_header(token), {"message": adt()}).status_code == 200
    assert fake_ingest.call_args.args[1]["username"] == "it.admin"


@pytest.mark.parametrize("who", ["physician", "nurse", "pharmacist", "coordinator", "patient1"])
def test_other_roles_are_refused(client, enabled, fake_ingest, who):
    token = login(client, who).json()["token"]
    assert _post(client, auth_header(token)).status_code == 403
    fake_ingest.assert_not_called()


def test_a_real_physician_is_refused(client, enabled, fake_ingest):
    token = auth.create_token({"username": "dr.real", "role": "physician", "name": "Dr Real"})
    assert _post(client, auth_header(token)).status_code == 403
    fake_ingest.assert_not_called()


def test_the_demo_admin_is_refused(client, enabled, fake_ingest):
    token = login(client, "admin").json()["token"]
    resp = _post(client, auth_header(token))
    assert resp.status_code == 403 and "Demo" in resp.json()["detail"]
    fake_ingest.assert_not_called()


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong-token"}, {"Authorization": OPS_TOKEN}])
def test_no_or_a_wrong_token_is_refused(client, enabled, fake_ingest, headers):
    assert _post(client, headers).status_code == 401
    fake_ingest.assert_not_called()


@pytest.mark.parametrize("body", [{"messages": []}, {"messages": [1]}, {"msg": "x"}, {"messages": ["x"] * 101}])
def test_bad_bodies_are_400_and_never_echo_the_message(client, enabled, fake_ingest, body):
    resp = _post(client, auth_header(OPS_TOKEN), body)
    assert resp.status_code == 400 and "x" * 3 not in resp.text
    fake_ingest.assert_not_called()


def test_a_non_json_body_is_400(client, enabled, fake_ingest):
    resp = client.post("/ops/hl7/adt", headers=auth_header(OPS_TOKEN), content=adt())
    assert resp.status_code == 400 and "Diaz" not in resp.text


def test_an_oversized_body_is_413(client, enabled, fake_ingest):
    from app.routers import hl7_adt as routes

    with patch.object(routes, "MAX_BODY_BYTES", 1000):
        resp = _post(client, auth_header(OPS_TOKEN), {"messages": [adt() * 10]})
    assert resp.status_code == 413 and "Diaz" not in resp.text
    fake_ingest.assert_not_called()
