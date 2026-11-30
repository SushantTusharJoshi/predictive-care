"""Drug label interaction check from openFDA (https://api.fda.gov/drug/label.json, field drug_interactions).

For each pair of a patient's active medicines A and B: does the "Drug interactions" text of A's FDA label name B
(its generic name, or its class from app.services.med_knowledge.INDICATIONS), and the other way round. Text match
only: no severity grading, and a pair with no mention is never reported as safe.

Only generic drug names leave the server, never a patient identifier. One label per drug: the newest by
effective_time that has a drug_interactions section, first by exact openfda.generic_name, then (for salts such as
"ATORVASTATIN CALCIUM") by phrase, keeping a label whose generic name is that one ingredient. Labels are cached
in process for 24 hours, a missing label too, so a page view costs no openFDA call once each drug is cached.
OPENFDA_API_KEY raises openFDA's per-key limits when set; it is sent as a query value and never logged.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from itertools import combinations
from typing import Protocol

import httpx

from app.config import get_settings
from app.services.med_knowledge import _NOISE, INDICATIONS, normalize_med

logger = logging.getLogger(__name__)

OPENFDA_URL = "https://api.fda.gov/drug/label.json"
DAILYMED_URL = "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid={set_id}"
TTL_SECONDS = 24 * 3600
TIMEOUT_SECONDS = 8.0
EXCERPT_CHARS = 300


class LabelsUnavailable(Exception):
    """openFDA did not answer usefully (timeout, network error, 429 or 5xx). Never cached."""


class LabelSource(Protocol):
    async def fetch(self, generic: str) -> dict | None:
        """The label JSON for a generic name, None when openFDA has none; LabelsUnavailable when it fails."""


def _ingredient_words(name: str) -> list[str]:
    return [w for w in re.split(r"[^a-z]+", name.lower()) if w and w not in _NOISE]


class OpenFDAClient:
    def __init__(self, api_key: str = "", timeout: float = TIMEOUT_SECONDS, transport=None):
        self._api_key = api_key
        self._timeout = timeout
        self._transport = transport

    async def _search(self, http: httpx.AsyncClient, search: str, limit: int) -> list[dict]:
        params = {"search": search, "sort": "effective_time:desc", "limit": str(limit)}
        if self._api_key:
            params["api_key"] = self._api_key
        try:
            resp = await http.get(OPENFDA_URL, params=params)
        except httpx.HTTPError as exc:
            # the exception text can carry the URL, and the URL the key: log the type only
            logger.warning("openFDA label request failed: %s", type(exc).__name__)
            raise LabelsUnavailable from None
        if resp.status_code == 404:
            return []
        if resp.status_code != 200:
            logger.warning("openFDA label request returned HTTP %s", resp.status_code)
            raise LabelsUnavailable
        try:
            return resp.json().get("results") or []
        except ValueError:
            raise LabelsUnavailable from None

    async def fetch(self, generic: str) -> dict | None:
        name = generic.upper().replace('"', "")
        async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as http:
            exact = await self._search(
                http, f'openfda.generic_name.exact:"{name}" AND _exists_:drug_interactions', 1)
            if exact:
                return exact[0]
            want = _ingredient_words(generic)
            for label in await self._search(
                    http, f'openfda.generic_name:"{name}" AND _exists_:drug_interactions', 10):
                if any(_ingredient_words(g) == want for g in label.get("openfda", {}).get("generic_name", [])):
                    return label
        return None


class CachedLabels:
    """One fetch per drug per TTL, per process. A missing label is cached; a failure is not."""

    def __init__(self, source: LabelSource, ttl: float = TTL_SECONDS, clock: Callable[[], float] = time.monotonic):
        self.source, self.ttl, self.clock = source, ttl, clock
        self._cache: dict[str, tuple[float, dict | None]] = {}

    async def get(self, generic: str) -> dict | None:
        hit = self._cache.get(generic)
        if hit and hit[0] > self.clock():
            return hit[1]
        label = await self.source.fetch(generic)
        self._cache[generic] = (self.clock() + self.ttl, label)
        return label


_labels: CachedLabels | None = None


def labels() -> CachedLabels:
    global _labels
    if _labels is None:
        _labels = CachedLabels(OpenFDAClient(api_key=get_settings().openfda_api_key))
    return _labels


def set_label_source(source: CachedLabels | None) -> None:
    """Tests put a fake behind the route; None goes back to openFDA."""
    global _labels
    _labels = source


# ---------- the text match ----------

def _terms(generic: str) -> list[tuple[str, str]]:
    """(kind, term) to look for when checking another label for this drug: its name, then its class."""
    out = [("name", generic)]
    if generic in INDICATIONS:
        out.append(("class", INDICATIONS[generic][0]))
    return out


def _pattern(term: str) -> re.Pattern:
    words = r"[\s-]+".join(re.escape(w) for w in term.split())
    return re.compile(rf"\b{words}(?:s|es)?\b", re.I)


def _excerpt(text: str, start: int, end: int) -> str:
    """The sentence holding text[start:end], cut to about EXCERPT_CHARS around the match."""
    left = max(text.rfind(". ", 0, start), text.rfind("\n", 0, start))
    left = 0 if left < 0 else left + 1
    right = min((i for i in (text.find(". ", end), text.find("\n", end)) if i >= 0), default=len(text) - 1) + 1
    s, e = left, right
    if e - s > EXCERPT_CHARS:
        s = max(s, start - EXCERPT_CHARS // 2)
        e = min(e, s + EXCERPT_CHARS)
        # cut at whole words
        if s > left and (sp := text.find(" ", s, start)) >= 0:
            s = sp + 1
        if e < right and (sp := text.rfind(" ", end, e)) >= 0:
            e = sp
    out = re.sub(r"\s+", " ", text[s:e]).strip()
    return ("..." if s > left else "") + out + ("..." if e < right else "")


def _label_meta(label: dict) -> dict:
    eff = str(label.get("effective_time", ""))
    set_id = label.get("set_id", "")
    return {"set_id": set_id,
            "effective_time": f"{eff[:4]}-{eff[4:6]}-{eff[6:8]}" if len(eff) == 8 else eff or None,
            "dailymed_url": DAILYMED_URL.format(set_id=set_id) if set_id else None}


def check_label(label_of: str, label: dict | None, other: str) -> dict:
    """Does label_of's label mention other (by name, else by class)?"""
    if label is None:
        return {"label_of": label_of, "status": "no_label"}
    text = "\n".join(label.get("drug_interactions") or [])
    for kind, term in _terms(other):
        m = _pattern(term).search(text)
        if m:
            return {"label_of": label_of, "status": "found", "match": kind, "term": term,
                    "excerpt": _excerpt(text, m.start(), m.end()), **_label_meta(label)}
    return {"label_of": label_of, "status": "not_found", **_label_meta(label)}


async def interaction_check(medication_names: list[str], source: CachedLabels | None = None) -> dict:
    """The per-pair result for a patient's active medicines. LabelsUnavailable propagates to the route."""
    generics = sorted({g for g in (normalize_med(n) for n in medication_names) if g})
    if len(generics) < 2:
        return {"status": "too_few", "medicines": generics, "labels": [], "pairs": []}
    source = source or labels()
    found = await asyncio.gather(*(source.get(g) for g in generics))
    by_drug = dict(zip(generics, found, strict=True))
    pairs = []
    for a, b in combinations(generics, 2):
        checks = [check_label(a, by_drug[a], b), check_label(b, by_drug[b], a)]
        pairs.append({"drug_a": a, "drug_b": b, "found": any(c["status"] == "found" for c in checks),
                      "checks": checks})
    return {"status": "checked", "medicines": generics,
            "labels": [{"drug": g, "found": by_drug[g] is not None, **(_label_meta(by_drug[g]) if by_drug[g] else {})}
                       for g in generics],
            "pairs": pairs}
