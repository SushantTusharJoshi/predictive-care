"""Drug label interaction check from openFDA (https://api.fda.gov/drug/label.json, field drug_interactions).

For each pair of a patient's active medicines A and B: does the "Drug interactions" text of A's FDA label name B
(its generic name, its class from app.services.med_knowledge.INDICATIONS, or a label name of that class from
med_knowledge.LABEL_CLASS_TERMS), and the other way round. Whole words, any case, plural tolerant. Text match
only: no severity grading, and a pair with no mention is never reported as safe.

The excerpt is one sentence of the label. When several match, prose comes before rows of a flattened data table,
then the strongest label wording (below), then sentences that state an interaction ("concomitant", "may", "risk",
...), trial narrative ("randomized", "placebo", ...) last. When only a table row matches, the excerpt says so and
points to the label.

Label wording: each found pair gets the strongest of a fixed list of phrases in the quoted sentences of both
labels (Contraindicated, Avoid, Severe, Monitor, Adjust dose; Mentioned when none, or when the mention is only in a
table). It reports the label's own words with their place in the excerpt, not a clinical grade.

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
from app.services.med_knowledge import _NOISE, INDICATIONS, LABEL_CLASS_TERMS, normalize_med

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

# words that state an interaction, and words of a trial or study narrative: the first rank a sentence up, the
# second down, when several sentences of a label match
_INTERACTION = re.compile(r"\b(co-?administ\w*|concomitant\w*|avoid\w*|monitor\w*|increas\w*|decreas\w*|"
                          r"dual blockade|may|risks?|reduc\w*|potentiat\w*|not recommended|contraindicat\w*|"
                          r"caution\w*|toxicity|combined with|result(s|ed)? in|lead(s)? to)\b", re.I)
_TRIAL = re.compile(r"\b(randomi[sz]ed|placebo|trials?|study|studies|enrolled|endpoints?|median of|"
                    r"followed (them|up)|patients receiving)\b", re.I)
# where label text breaks into sentences: after . ! ? before a capital, at bullets, before a section number
# ("7.1 Diuretics") and after a highlights cross-reference ("( 7.1 )")
_BREAKS = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\u2022])|\s*\u2022\s*|\s+(?=\d+(?:\.\d+)+\s+[A-Z])|"
                     r"(?<=\))\s+(?=[A-Z][A-Za-z -]{2,40}:)")
TABLE_FALLBACK = "Mentioned in a data table in the label; open the label to read it"


# label wording levels, strongest first, with the phrases that set them: whole words, any case
WORDING_LEVELS = (
    ("Contraindicated", ("contraindicated",)),
    ("Avoid", ("avoid", "do not (?:co-?)?administer", "should not be used")),
    ("Severe", ("severe", "serious", "life-threatening", "fatal")),
    ("Monitor", ("monitor", "monitoring", "closely observe")),
    ("Adjust dose", ("dose adjustment", "reduce the dose", "adjust the dose", "dosage adjustment")),
)
MENTIONED = "Mentioned"
_WORDING = [(level, re.compile(r"\b(?:" + "|".join(t.replace(" ", r"\s+") for t in triggers) + r")\b", re.I))
            for level, triggers in WORDING_LEVELS]


def wording(text: str) -> tuple[int, str, re.Match | None]:
    """(rank, level, match) of the strongest level in text, the earliest match of that level; rank 0 is strongest
    and Mentioned (no match) is last."""
    for rank, (level, rx) in enumerate(_WORDING):
        if m := rx.search(text):
            return rank, level, m
    return len(_WORDING), MENTIONED, None


def label_wording(checks: list[dict]) -> dict | None:
    """The strongest wording in the found checks' excerpts, the first label on a tie; None when neither found the
    other. span is the trigger's [start, end) in from_label's excerpt; a table-only mention is Mentioned."""
    best = None
    for c in checks:
        if c["status"] != "found":
            continue
        rank, level, m = wording(c["excerpt"]) if c["excerpt_kind"] == "prose" else (len(_WORDING), MENTIONED, None)
        if best is None or rank < best[0]:
            best = (rank, {"level": level, "trigger": m.group(0) if m else None, "from_label": c["label_of"],
                           "span": [m.start(), m.end()] if m else None})
    return best[1] if best else None


def _terms(generic: str) -> list[tuple[str, str]]:
    """(kind, term) to look for when checking another label for this drug: its name, its class, the class's
    label names (med_knowledge.LABEL_CLASS_TERMS)."""
    out = [("name", generic)]
    if generic in INDICATIONS:
        cls = INDICATIONS[generic][0]
        out += [("class", cls)] + [("class", t) for t in LABEL_CLASS_TERMS.get(cls, ())]
    return out


def _pattern(term: str) -> re.Pattern:
    """Whole words, any case, plural tolerant; a space or a hyphen between words."""
    words = r"[\s-]+".join(re.escape(w) for w in re.split(r"[\s-]+", term))
    return re.compile(rf"\b{words}(?:s|es)?\b", re.I)


def _sentences(text: str) -> list[str]:
    return [t for t in (re.sub(r"\s+", " ", x).strip() for x in _BREAKS.split(text)) if t]


# tokens of a pharmacokinetic table flattened into text ("Furosemide 40 mg 850 mg metformin 1.09 1.22", "AUC = AUC inf")
_TABLE_TOKENS = {"mg", "mcg", "ml", "auc", "cmax", "c", "max", "inf", "=", "<", ">", "hr", "ratio"}


def _is_table(sentence: str) -> bool:
    """A table row flattened into text: a large share of numbers, units and pharmacokinetic terms."""
    tokens = sentence.lower().split()
    tabular = sum(any(ch.isdigit() for ch in t) or t.strip("(),;:") in _TABLE_TOKENS for t in tokens)
    return tabular / max(len(tokens), 1) > 0.3


def _cut(sentence: str, start: int, end: int) -> str:
    """The sentence, or about EXCERPT_CHARS of it around the match, cut at whole words."""
    if len(sentence) <= EXCERPT_CHARS:
        return sentence
    s = max(0, min(start - EXCERPT_CHARS // 2, len(sentence) - EXCERPT_CHARS))
    e = min(len(sentence), s + EXCERPT_CHARS)
    if s > 0 and (sp := sentence.find(" ", s, start)) >= 0:
        s = sp + 1
    if e < len(sentence) and (sp := sentence.rfind(" ", end, e)) >= 0:
        e = sp
    return ("..." if s > 0 else "") + sentence[s:e].strip() + ("..." if e < len(sentence) else "")


def _as_written(words: str) -> str:
    """The matched words in lower case, keeping abbreviations and numerals ("ACE inhibitors", "angiotensin II")."""
    return " ".join(w if len(w) > 1 and w.isupper() else w.lower() for w in words.split())


def check_label(label_of: str, label: dict | None, other: str) -> dict:
    """Does label_of's label mention other (by name or class)? Of the matching sentences, prose before table rows,
    then the strongest label wording, then the ones that state an interaction, trial narrative last; a name before a
    class on a tie."""
    if label is None:
        return {"label_of": label_of, "status": "no_label"}
    found, impact = [], ""
    for n, sentence in enumerate(_sentences("\n".join(label.get("drug_interactions") or []))):
        # labels in the "Clinical Impact / Intervention / Examples" layout name the drugs in "Examples:" and the
        # effect in "Clinical Impact:"; quote both, so the excerpt says what the interaction is
        if "Clinical Impact:" in sentence:
            impact = sentence[sentence.index("Clinical Impact:"):]
        elif sentence.startswith("Examples:") and impact:
            sentence = f"{impact} {sentence}"
        for kind, term in _terms(other):
            if m := _pattern(term).search(sentence):
                score = 2 * len(_INTERACTION.findall(sentence)) - 3 * len(_TRIAL.findall(sentence))
                excerpt = _cut(sentence, m.start(), m.end())
                table = _is_table(sentence)
                found.append(((table, wording(excerpt)[0], -score, kind != "name", n), kind, m, excerpt))
                break
    if not found:
        return {"label_of": label_of, "status": "not_found", **_label_meta(label)}
    (table, *_), kind, m, excerpt = min(found, key=lambda f: f[0])
    return {"label_of": label_of, "status": "found", "match": kind, "term": _as_written(m.group(0)),
            "excerpt": TABLE_FALLBACK if table else excerpt,
            "excerpt_kind": "table" if table else "prose", **_label_meta(label)}


def _label_meta(label: dict) -> dict:
    eff = str(label.get("effective_time", ""))
    set_id = label.get("set_id", "")
    return {"set_id": set_id,
            "effective_time": f"{eff[:4]}-{eff[4:6]}-{eff[6:8]}" if len(eff) == 8 else eff or None,
            "dailymed_url": DAILYMED_URL.format(set_id=set_id) if set_id else None}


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
                      "label_wording": label_wording(checks), "checks": checks})
    return {"status": "checked", "medicines": generics,
            "labels": [{"drug": g, "found": by_drug[g] is not None, **(_label_meta(by_drug[g]) if by_drug[g] else {})}
                       for g in generics],
            "pairs": pairs}
