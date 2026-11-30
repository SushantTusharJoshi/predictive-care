"""Drug label interaction check (app/services/fda_labels.py, app/routers/interactions.py).

openFDA is never called: the matching and the cache run on a fake label source, and the HTTP client on an
httpx.MockTransport that records every request it was sent.
"""
import asyncio
import json
import logging
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest

from app.data import database_pg as db
from app.data import portal_store as store
from app.services import fda_labels as f
from tests.conftest import auth_header

PID = "00000000-0000-0000-0000-000000000001"


def label(set_id: str, text: str, effective="20261116", generic="X") -> dict:
    return {"set_id": set_id, "effective_time": effective, "drug_interactions": [text],
            "openfda": {"generic_name": [generic]}}


LISINOPRIL = label("lis-1", "7 DRUG INTERACTIONS 7.1 Diuretics: excessive drop in blood pressure. "
                   "Lithium: symptoms of lithium toxicity. Use with an angiotensin receptor blocker raises potassium.")
METFORMIN = label("met-1", "Carbonic anhydrase inhibitors may cause metabolic acidosis. Furosemide increased "
                  "metformin plasma levels in a single-dose study. Alcohol potentiates the effect on lactate.")
FUROSEMIDE = label("fur-1", "Sucralfate reduces the natriuretic effect. Lithium clearance is reduced.")


class FakeSource:
    def __init__(self, labels: dict, fail: bool = False):
        self.labels, self.fail, self.calls = labels, fail, []

    async def fetch(self, generic):
        self.calls.append(generic)
        if self.fail:
            raise f.LabelsUnavailable
        return self.labels.get(generic)


def run(meds, source):
    return asyncio.run(f.interaction_check(meds, f.CachedLabels(source)))


def pair(result, a, b):
    return next(p for p in result["pairs"] if {p["drug_a"], p["drug_b"]} == {a, b})


def test_name_match_returns_the_sentence_and_label():
    r = run(["Metformin 500 MG Oral Tablet", "furosemide"], FakeSource({"metformin": METFORMIN, "furosemide": FUROSEMIDE}))
    p = pair(r, "metformin", "furosemide")
    assert p["found"] is True
    met = next(c for c in p["checks"] if c["label_of"] == "metformin")
    assert (met["status"], met["match"], met["term"]) == ("found", "name", "furosemide")
    assert met["excerpt"] == "Furosemide increased metformin plasma levels in a single-dose study."
    assert met["set_id"] == "met-1" and met["effective_time"] == "2026-11-16"
    assert met["dailymed_url"] == "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=met-1"
    fur = next(c for c in p["checks"] if c["label_of"] == "furosemide")
    assert fur["status"] == "not_found"


def test_long_sentence_excerpt_is_cut_at_words_around_the_match():
    text = " ".join(["word"] * 120) + " furosemide " + " ".join(["more"] * 120) + "."
    c = f.check_label("metformin", label("met-1", text), "furosemide")
    assert "furosemide" in c["excerpt"] and len(c["excerpt"]) <= f.EXCERPT_CHARS + 6
    assert c["excerpt"].startswith("...word ") and c["excerpt"].endswith(" more...")


def test_no_match_is_not_found_never_safe():
    r = run(["lisinopril", "metformin"], FakeSource({"lisinopril": LISINOPRIL, "metformin": METFORMIN}))
    p = pair(r, "lisinopril", "metformin")
    assert p["found"] is False
    assert [c["status"] for c in p["checks"]] == ["not_found", "not_found"]
    assert "safe" not in str(r).lower()


def test_class_match_uses_med_knowledge_classes():
    # losartan is an "angiotensin receptor blocker" in med_knowledge.INDICATIONS; the label names the class only
    r = run(["lisinopril", "losartan"], FakeSource({"lisinopril": LISINOPRIL, "losartan": FUROSEMIDE}))
    lis = next(c for c in pair(r, "lisinopril", "losartan")["checks"] if c["label_of"] == "lisinopril")
    assert (lis["status"], lis["match"], lis["term"]) == ("found", "class", "angiotensin receptor blocker")
    assert "angiotensin receptor blocker" in lis["excerpt"]


def test_missing_label_is_reported_per_drug():
    r = run(["lisinopril", "gabapentin"], FakeSource({"lisinopril": LISINOPRIL}))
    assert {lb["drug"]: lb["found"] for lb in r["labels"]} == {"gabapentin": False, "lisinopril": True}
    gab = next(c for c in pair(r, "lisinopril", "gabapentin")["checks"] if c["label_of"] == "gabapentin")
    assert gab == {"label_of": "gabapentin", "status": "no_label"}


def test_fewer_than_two_medicines_calls_nothing():
    src = FakeSource({})
    r = run(["metformin", "Metformin hydrochloride"], src)
    assert (r["status"], r["pairs"], src.calls) == ("too_few", [], [])


def test_unavailable_propagates_and_is_not_cached():
    src = FakeSource({}, fail=True)
    cache = f.CachedLabels(src)
    with pytest.raises(f.LabelsUnavailable):
        asyncio.run(f.interaction_check(["lisinopril", "metformin"], cache))
    src.fail = False
    asyncio.run(f.interaction_check(["lisinopril", "metformin"], cache))
    assert src.calls.count("lisinopril") == 2


def test_cache_hit_within_ttl_and_refetch_after():
    now = [0.0]
    src = FakeSource({"lisinopril": LISINOPRIL})
    cache = f.CachedLabels(src, clock=lambda: now[0])
    for _ in range(3):
        asyncio.run(f.interaction_check(["lisinopril", "gabapentin"], cache))
    assert src.calls == ["gabapentin", "lisinopril"]          # one fetch each, the missing label cached too
    now[0] = f.TTL_SECONDS + 1
    asyncio.run(cache.get("lisinopril"))
    assert src.calls.count("lisinopril") == 2


# ---------- the HTTP client, on a mock transport ----------

def client_with(handler, api_key=""):
    sent = []

    def record(request):
        sent.append(request)
        return handler(request)

    return f.OpenFDAClient(api_key=api_key, transport=httpx.MockTransport(record)), sent


def test_client_queries_exact_generic_name_newest_first():
    c, sent = client_with(lambda r: httpx.Response(200, json={"results": [LISINOPRIL]}))
    assert asyncio.run(c.fetch("lisinopril")) == LISINOPRIL
    [req] = sent
    assert req.url.host == "api.fda.gov" and req.url.path == "/drug/label.json"
    assert req.url.params["search"] == 'openfda.generic_name.exact:"LISINOPRIL" AND _exists_:drug_interactions'
    assert (req.url.params["sort"], req.url.params["limit"]) == ("effective_time:desc", "1")
    assert "api_key" not in req.url.params


def test_client_falls_back_to_the_single_ingredient_salt():
    combo = label("combo", "x", generic="AMLODIPINE AND ATORVASTATIN")
    salt = label("salt", "x", generic="ATORVASTATIN CALCIUM")

    def handler(r):
        if ".exact" in r.url.params["search"]:
            return httpx.Response(404, json={"error": {"code": "NOT_FOUND"}})
        return httpx.Response(200, json={"results": [combo, salt]})

    c, sent = client_with(handler)
    assert asyncio.run(c.fetch("atorvastatin"))["set_id"] == "salt"
    assert len(sent) == 2


def test_client_missing_label_is_none():
    c, _ = client_with(lambda r: httpx.Response(404, json={"error": {"code": "NOT_FOUND"}}))
    assert asyncio.run(c.fetch("notadrug")) is None


@pytest.mark.parametrize("handler", [
    lambda r: (_ for _ in ()).throw(httpx.ReadTimeout("timed out", request=r)),
    lambda r: (_ for _ in ()).throw(httpx.ConnectError("down", request=r)),
    lambda r: httpx.Response(429, json={}),
    lambda r: httpx.Response(503, text="busy"),
])
def test_client_timeout_and_errors_are_unavailable(handler):
    c, _ = client_with(handler)
    with pytest.raises(f.LabelsUnavailable):
        asyncio.run(c.fetch("lisinopril"))


def test_api_key_is_sent_but_never_logged(caplog):
    key = "test-key-not-real-123"

    def handler(r):
        raise httpx.ReadTimeout(f"timed out {r.url}", request=r)

    c, sent = client_with(handler, api_key=key)
    with caplog.at_level(logging.DEBUG), pytest.raises(f.LabelsUnavailable) as exc:
        asyncio.run(c.fetch("lisinopril"))
    assert sent[0].url.params["api_key"] == key
    assert key not in caplog.text and key not in repr(exc.value) and exc.value.__cause__ is None


# ---------- the route ----------

def _login(client, username):
    return auth_header(client.post("/auth/login", json={"username": username, "password": username}).json()["token"])


@pytest.fixture()
def route(monkeypatch):
    src = FakeSource({"lisinopril": LISINOPRIL, "metformin": METFORMIN, "furosemide": FUROSEMIDE})
    f.set_label_source(f.CachedLabels(src))
    monkeypatch.setattr(store, "active_medication_names", AsyncMock(return_value=["metformin", "furosemide"]))
    audit = AsyncMock()
    monkeypatch.setattr(db, "log_audit", audit)
    yield src, audit
    f.set_label_source(None)


def test_route_returns_pairs_and_note_and_audits_counts_only(client, route):
    src, audit = route
    resp = client.get(f"/patients/{PID}/interaction-check", headers=_login(client, "ph.chen"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["pairs"][0]["found"] is True
    assert body["note"].startswith("From FDA drug label text via openFDA.")
    assert src.calls == ["furosemide", "metformin"]            # drug names only reach the label source
    audit.assert_awaited_once()
    args, kwargs = audit.await_args
    assert args[2] == "view_interaction_check" and kwargs["patient_id"] == PID
    assert kwargs["details"] == {"medicines": 2, "pairs": 1, "pairs_found": 1}


def test_route_unavailable_is_503_with_the_fallback_text(client, route):
    route[0].fail = True
    resp = client.get(f"/patients/{PID}/interaction-check", headers=_login(client, "physician"))
    assert resp.status_code == 503
    assert resp.json()["detail"] == "Label check unavailable, try again or use Drugs.com."


# ---------- real label text (tests/fixtures/openfda_labels.json, saved from openFDA on 2026-11-30) ----------

REAL = json.loads((Path(__file__).parent / "fixtures" / "openfda_labels.json").read_text())


def real_check(label_of, other):
    return f.check_label(label_of, REAL[label_of], other)


def test_real_furosemide_lisinopril_found_by_class_both_ways():
    lis = real_check("lisinopril", "furosemide")
    assert (lis["status"], lis["match"], lis["term"], lis["excerpt_kind"]) == ("found", "class", "diuretics", "prose")
    assert "Initiation of lisinopril in patients on diuretics may result in excessive reduction of blood pressure." \
        in lis["excerpt"]
    assert lis["set_id"] == "a33d860a-1e17-45b7-aede-51ab3223bebd"
    fur = real_check("furosemide", "lisinopril")
    assert (fur["match"], fur["term"]) == ("class", "angiotensin-converting enzyme inhibitors")
    assert fur["excerpt"].startswith("Furosemide combined with angiotensin-converting enzyme inhibitors")


def test_real_furosemide_metformin_quotes_prose_not_the_pharmacokinetic_table():
    met = real_check("metformin", "furosemide")
    # the label names furosemide only in a flattened table; the prose sentence names it by class
    assert (met["match"], met["term"], met["excerpt_kind"]) == ("class", "diuretics", "prose")
    assert met["excerpt"].startswith("Clinical Impact: Certain drugs tend to produce hyperglycemia")
    assert "Thiazides and other diuretics" in met["excerpt"] and "850 mg" not in met["excerpt"]
    assert len(met["excerpt"]) <= f.EXCERPT_CHARS + 6
    assert real_check("furosemide", "metformin")["status"] == "not_found"


def test_real_table_only_mention_falls_back_to_the_label_link():
    for drug in ("propranolol", "glyburide"):           # in metformin's label only inside the table
        c = real_check("metformin", drug)
        assert (c["status"], c["excerpt_kind"], c["excerpt"]) == ("found", "table", f.TABLE_FALLBACK)
        assert c["dailymed_url"].endswith("7e41818c-60e9-4bcf-9586-7bb8d33d5e89")


def test_real_lisinopril_losartan_quotes_the_interaction_not_the_trial():
    for label_of, other in (("lisinopril", "losartan"), ("losartan", "lisinopril")):
        c = real_check(label_of, other)
        assert c["status"] == "found" and "Dual blockade of the RAS" in c["excerpt"], c
        assert "randomized" not in c["excerpt"] and "placebo" not in c["excerpt"]
    assert real_check("losartan", "lisinopril")["term"] == "ACE inhibitors"


def test_whole_words_plural_tolerant_and_no_adjective_diuretic():
    assert f._pattern("ACE inhibitor").search("Dual blockade with ace inhibitors.")
    assert f._pattern("angiotensin-converting enzyme inhibitor").search("angiotensin converting enzyme inhibitors")
    assert not f._pattern("statin").search("simvastatin")
    loop = [t for k, t in f._terms("furosemide") if k == "class"]
    assert not any(f._pattern(t).search("reduced diuretic, natriuretic, and antihypertensive effects") for t in loop)


def test_label_class_terms_belong_to_catalogue_classes():
    from app.services.med_knowledge import INDICATIONS, LABEL_CLASS_TERMS
    assert set(LABEL_CLASS_TERMS) <= {c for c, _, _ in INDICATIONS.values()}
