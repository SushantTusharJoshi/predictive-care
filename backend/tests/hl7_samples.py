"""Sample HL7 v2 ADT messages for tests/test_hl7_adt.py and tests/test_hl7_adt_pg.py. Synthetic names and MRNs only."""


def adt(event: str = "A01", control_id: str = "MSG0001", mrn: str = "PC-0000001", visit: str = "V1001",
        patient_class: str = "E", admit: str = "202611281430", dg1: str | None = None,
        attending: str = "1234^Rivera^Ana^^^Dr", disposition: str = "", evn_when: str = "202611281430",
        sender: str = "EPIC^HOSP", sep: str = "\r") -> str:
    """One ADT message. `sender` is MSH-3^MSH-4 split on the caret into the two fields."""
    app, facility = sender.split("^")
    dg1 = dg1 if dg1 is not None else "DG1|1||I21.4^Non-ST elevation myocardial infarction^I10|Chest pain||A"
    segments = [
        f"MSH|^~\\&|{app}|{facility}|PCARE|PCARE|202611281431||ADT^{event}^ADT_{event}|{control_id}|P|2.5.1",
        f"EVN|{event}|202611281431|||nurse1|{evn_when}",
        f"PID|1||{mrn}^^^HOSP^MR~998877^^^STATE^SS||Diaz^Ana^M||19560314|F",
        _pv1(patient_class, attending, visit, disposition, admit),
    ]
    if dg1:
        segments.append(dg1)
    return sep.join(segments) + sep


def _pv1(patient_class: str, attending: str, visit: str, disposition: str, admit: str) -> str:
    fields = [""] * 45
    fields[0], fields[1], fields[2], fields[3] = "PV1", "1", patient_class, "ER^01^A"
    fields[7], fields[19], fields[36], fields[44] = attending, visit, disposition, admit
    return "|".join(fields)
