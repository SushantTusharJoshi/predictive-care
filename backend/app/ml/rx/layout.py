"""Layout-free reading: find the rows by their printed labels instead of fixed positions (numpy and Pillow only).

reader.py knows where every value row of our own form sits. A photo of that form, or another clinic's form, puts
the rows elsewhere, so this path finds them from the page itself:

1. ink_map: the page scaled to CANONICAL_WIDTH, deskewed, red channel as ink (as reader.normalized_ink). Long
   straight rules (table borders, underlines) are erased so they do not join text into one block.
2. phrases: connected ink blobs, joined left to right across gaps narrower than JOIN pixels: a printed label and
   the value written after it usually come out as separate phrases, the words of one value as one.
3. Each phrase is cut into a strip (its own height plus a margin, resized to reader.STRIP_H) and read with the
   layout network (reader_layout.npz, the same GlyphNet, trained by train_reader.py --layouts on the generated
   layouts) and reader.decode.
4. Labels: a phrase whose first word is one of LABELS ("Date", "Pt", "DOB", "All", "Rx", "Sig", "Disp", "Qty",
   "Ref", ...) starts that field. The value is the rest of that phrase plus the phrases to its right on the same
   line, up to the next label; when there are none, the phrases just below it in the same column (a table header).
5. The values are assembled as the fixed-layout reader's rows and go through the same cleaners and parse_fields;
   the date is re-read with reader.reread_date over every layout's date formats, future dates included.

A page with fewer than MIN_LABELS labels is not read as a form (confidence 0), so the result abstains.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from app.ml.rx import reader as R

MODEL_PATH = Path(__file__).with_name("reader_layout.npz")              # trained with the 12 TRAIN fonts
BASE_MODEL_PATH = Path(__file__).with_name("reader_layout_base.npz")    # main's layouts-only network, unchanged
CANONICAL_WIDTH = 1200
INK_MIN = 0.35            # an ink pixel for segmentation
RULE_H, RULE_V = 90, 70   # horizontal / vertical runs at least this long are rules, erased before segmentation
JOIN = 9                  # blobs closer than 2 * JOIN pixels on one line join into a phrase
MIN_H, MAX_H, MIN_W = 8, 90, 5
PAD = 0.3                 # strip margin above and below a phrase, in multiples of its height
SIZE_PER_H = 0.8          # nominal font size = phrase height / SIZE_PER_H (only the decoder's advances use it)
MIN_LABELS = 3
ROW_TOL = 0.6             # two phrases share a row when their vertical centres are this share of the taller apart

# label word -> field; matched on the first word of a phrase, lower case, letters and "/" only
LABELS = {
    "date": "date", "dated": "date",
    "patient": "patient", "pt": "patient", "name": "patient",
    "dob": "dob", "birth": "dob",
    "allergies": "allergies", "allergy": "allergies", "all": "allergies",
    "rx": "drug", "medication": "drug", "medications": "drug", "drug": "drug",
    "sig": "sig", "directions": "sig", "instructions": "sig",
    "disp": "disp", "dispense": "disp", "qty": "disp", "quantity": "disp",
    "refills": "refills", "refill": "refills", "ref": "refills",
    "ht": "other", "wt": "other", "f/u": "other", "fu": "other", "prescriber": "prescriber",
}
SHORT_EXACT = 3           # label words this short must be read exactly; longer ones may be a near miss
NEAR = 0.75               # similarity for a longer label word


@dataclass
class Phrase:
    box: tuple[int, int, int, int]      # x0, y0, x1, y1 in ink pixels
    text: str = ""
    confidence: float = 0.0
    peaks: list = field(default_factory=list)
    probs: object = None
    adv: object = None
    x_origin: float = 0.0               # ink x of strip column 0
    scale: float = 1.0                  # strip pixels per ink pixel

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2

    @property
    def h(self) -> int:
        return self.box[3] - self.box[1]


# ---------------------------------------------------------------- page to phrases

def canonical(image):
    """The page scaled to CANONICAL_WIDTH wide, and the scale used."""
    from PIL import Image

    rgb = R.load_rgb(image)
    k = CANONICAL_WIDTH / rgb.width
    if rgb.width != CANONICAL_WIDTH:
        rgb = rgb.resize((CANONICAL_WIDTH, max(1, round(rgb.height * k))), Image.BICUBIC)
    return rgb, k


def ink_map(rgb, angle: float | None = None):
    """(ink in [0, 1], skew angle) for a canonical page: red channel, deskewed, paper at the 90th percentile."""
    import numpy as np
    from PIL import Image

    from app.ml.rx.extract import estimate_skew

    red = rgb.getchannel("R")
    if angle is None:
        lo, hi = red.getextrema()
        angle = estimate_skew(np.asarray(red)) if hi > lo else 0.0
    if angle:
        red = red.rotate(-angle, resample=Image.BICUBIC, fillcolor=255, expand=False)
    arr = np.asarray(red, dtype=np.float32)
    paper = np.percentile(arr, 90)
    span = float(np.clip(paper - np.percentile(arr, 0.5), 80.0, 230.0))
    return np.clip((paper - arr) / span, 0.0, 1.0), angle


def components(b) -> list[list[int]]:
    """Bounding boxes [x0, y0, x1, y1] of the 8-connected True regions of a bool array (row runs + union-find)."""
    import numpy as np

    parent: list[int] = []

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    runs = []
    prev: list[tuple[int, int, int]] = []
    pad = np.zeros((b.shape[0], 1), dtype=np.int8)
    d = np.diff(np.concatenate([pad, b.astype(np.int8), pad], axis=1), axis=1)
    by_row: dict[int, list[tuple[int, int]]] = {}
    rr, ss = np.nonzero(d == 1)
    _, ee = np.nonzero(d == -1)
    for r, s, e in zip(rr.tolist(), ss.tolist(), ee.tolist(), strict=True):
        by_row.setdefault(r, []).append((s, e))
    for y in range(b.shape[0]):
        cur = []
        j = 0
        for s, e in by_row.get(y, ()):
            idx = len(parent)
            parent.append(idx)
            while j < len(prev) and prev[j][1] < s:     # runs touch 8-connected when they overlap by a pixel shift
                j += 1
            k = j
            while k < len(prev) and prev[k][0] <= e:
                a, c = find(idx), find(prev[k][2])
                if a != c:
                    parent[max(a, c)] = min(a, c)
                k += 1
            cur.append((s, e, idx))
            runs.append((y, s, e, idx))
        prev = cur
    boxes: dict[int, list[int]] = {}
    for y, s, e, idx in runs:
        r = find(idx)
        bx = boxes.get(r)
        if bx is None:
            boxes[r] = [s, y, e, y + 1]
        else:
            bx[0], bx[1], bx[2], bx[3] = min(bx[0], s), min(bx[1], y), max(bx[2], e), max(bx[3], y + 1)
    return list(boxes.values())


def _long_runs(b, min_len: int):
    """Mask of the horizontal runs of True at least min_len long (rows of a bool array)."""
    import numpy as np

    out = np.zeros_like(b)
    pad = np.zeros((b.shape[0], 1), dtype=np.int8)
    d = np.diff(np.concatenate([pad, b.astype(np.int8), pad], axis=1), axis=1)
    rows, starts = np.nonzero(d == 1)
    _, ends = np.nonzero(d == -1)
    for r, s, e in zip(rows, starts, ends, strict=True):
        if e - s >= min_len:
            out[r, s:e] = True
    return out


def _erase_runs(b, min_len: int):
    """b without its horizontal rules: runs at least min_len long, looked for on each row joined with the row below
    (an antialiased or slightly slanted rule breaks up on single rows), erased with a pixel either side."""
    near = b.copy()
    near[:-1] |= b[1:]
    rule = _long_runs(near, min_len)
    rule[1:] |= rule[:-1]
    grown = rule.copy()
    grown[1:] |= rule[:-1]
    grown[:-1] |= rule[1:]
    return b & ~grown


def phrase_boxes(ink) -> list[tuple[int, int, int, int]]:
    """Phrase boxes on an ink map: rules erased, blobs joined across gaps under 2 * JOIN, size-filtered."""
    import numpy as np

    b = _erase_runs(ink > INK_MIN, RULE_H)
    b = _erase_runs(b.T, RULE_V).T
    k = JOIN
    cs = np.cumsum(np.pad(b, ((0, 0), (k + 1, k))), axis=1, dtype=np.int32)
    joined = (cs[:, 2 * k + 1:] - cs[:, :-2 * k - 1]) > 0
    out = []
    for x0, y0, x1, y1 in components(joined):
        x0, x1 = x0 + 0, x1   # the join widens a blob by k on each side: shrink back to the ink
        cols = np.nonzero(b[y0:y1, x0:x1].any(axis=0))[0]
        rows = np.nonzero(b[y0:y1, x0:x1].any(axis=1))[0]
        if not len(cols):
            continue
        bx = (x0 + int(cols[0]), y0 + int(rows[0]), x0 + int(cols[-1]) + 1, y0 + int(rows[-1]) + 1)
        h, w = bx[3] - bx[1], bx[2] - bx[0]
        if MIN_H <= h <= MAX_H and w >= MIN_W:
            out.append(bx)
    return sorted(out, key=lambda bx: (bx[1], bx[0]))


def phrase_strip(ink, box):
    """(strip, x_origin, scale, Row) for a phrase box: its height plus PAD above and below, STRIP_H pixels high."""
    x0, y0, x1, y1 = box
    h = y1 - y0
    top, bottom = round(y0 - PAD * h), round(y1 + PAD * h)
    size = max(10, round(h / SIZE_PER_H))
    # reader.row_strip cuts y - TOP * size .. y + BOTTOM * size; set y and size so that band is top .. bottom
    span = bottom - top
    row = R.Row("phrase", 0, size, max(0, x0 - 6), min(ink.shape[1], x1 + 6))
    import numpy as np
    from PIL import Image

    band = ink[max(top, 0):max(bottom, 1), row.x0:row.x1]
    if top < 0:
        band = np.pad(band, ((-top, 0), (0, 0)))
    scale = R.STRIP_H / span
    width = max(R.WIN, round(band.shape[1] * scale))
    strip = np.asarray(Image.fromarray(band).resize((width, R.STRIP_H), Image.BILINEAR), dtype=np.float32)
    return strip, float(row.x0), width / max(band.shape[1], 1), row


def read_phrases(ink, model: R.GlyphNet, boxes=None) -> list[Phrase]:
    out = []
    for box in boxes if boxes is not None else phrase_boxes(ink):
        strip, x_origin, scale, row = phrase_strip(ink, box)
        probs = model.predict_proba(R.windows(strip))
        adv = R.char_advances(model.classes, row, scale)
        text, conf, peaks = R.decode(probs, model.classes, model.none_index, adv)
        out.append(Phrase(box, text, conf, peaks, probs, adv, x_origin, scale))
    return out


# ---------------------------------------------------------------- labels and values

def _word(text: str) -> str:
    return re.sub(r"[^a-z/]", "", text.lower())


def _label_word(w: str) -> str | None:
    best = LABELS.get(w)
    if best is None and len(w) > SHORT_EXACT:
        scores = sorted(((difflib.SequenceMatcher(None, w, k).ratio(), k) for k in LABELS if len(k) > SHORT_EXACT),
                        reverse=True)
        if scores and scores[0][0] >= NEAR:
            best = LABELS[scores[0][1]]
    return best


def match_label(text: str) -> tuple[str, int] | None:
    """(field, number of characters of `text` the label takes) when the text starts with a label word.

    A label the reader split in two ("D irections") is tried joined when the first piece alone is not a label.
    """
    m = re.match(r"\s*([A-Za-z/]+)\.?\s*[:.;]?", text)
    if not m:
        return None
    best = _label_word(_word(m.group(1)))
    end = m.end()
    if best is None:
        m2 = re.match(r"\s*([A-Za-z/]+) ([a-z/]+)\.?\s*[:.;]?", text)
        if m2 and len(m2.group(1)) <= 2:
            best = _label_word(_word(m2.group(1) + m2.group(2)))
            end = m2.end()
    if best is None:
        return None
    rest = text[end:]
    # "Date of birth": two words
    if best == "date" and re.match(r"\s*of\s*b", rest.lower()):
        return "dob", end + len(re.match(r"\s*of\s*\S*", rest).group(0))
    return best, end


@dataclass
class Value:
    field: str
    label_box: tuple[int, int, int, int]
    parts: list = field(default_factory=list)   # (Phrase, index of the first peak of the value in that phrase)


def _peak_text(peaks) -> str:
    return " ".join("".join(ch for _, ch, _ in peaks).split())


def _label_peaks(p: Phrase, chars: int) -> int:
    """Index of the first peak after the first `chars` characters of the phrase's text (and any ':' or '.')."""
    text = ""
    for i, (_, ch, _) in enumerate(p.peaks):
        if len(" ".join(text.split())) >= chars and ch not in ":.;":
            return i
        text += ch
    return len(p.peaks)


def _same_row(a: Phrase, b: Phrase) -> bool:
    return abs(a.cy - b.cy) <= ROW_TOL * max(a.h, b.h)


def find_values(phrases: list[Phrase]) -> dict[str, Value]:
    """field -> Value for every label found (the first one of each field, top to bottom).

    A phrase that is not a label belongs to the nearest label on its left on the same row (vertical centres within
    ROW_TOL of the taller height). A label with nothing on its right takes the phrases just below it, within its
    column (a table header). The sig, which often wraps, also takes an unlabelled line just below its value.
    """
    labels: list[tuple[Phrase, str, int]] = []
    for p in phrases:
        hit = match_label(p.text)
        if hit:
            labels.append((p, hit[0], _label_peaks(p, hit[1])))
    label_ids = {id(p) for p, _, _ in labels}
    values = {id(p): Value(fld, p.box, [(p, first)] if first < len(p.peaks) else []) for p, fld, first in labels}
    free = [q for q in phrases if id(q) not in label_ids]
    taken: set[int] = set()
    for q in sorted(free, key=lambda q: q.box[0]):
        left = [p for p, _, _ in labels if _same_row(p, q) and p.box[2] <= q.box[0] + 4]
        if left:
            owner = max(left, key=lambda p: p.box[2])
            values[id(owner)].parts.append((q, 0))
            taken.add(id(q))
    for p, _, _ in labels:
        v = values[id(p)]
        if v.parts:
            continue
        right = min((o.box[0] for o, _, _ in labels if o is not p and _same_row(o, p) and o.box[0] > p.box[0]),
                    default=p.box[0] + 420)
        below = [q for q in free if id(q) not in taken and p.box[3] <= q.box[1] < p.box[3] + 3 * max(p.h, 12)
                 and p.box[0] - 20 <= (q.box[0] + q.box[2]) / 2 < right]
        if below:
            first = min(below, key=lambda q: q.box[1])
            row = [q for q in below if _same_row(q, first)]
            v.parts += [(q, 0) for q in sorted(row, key=lambda q: q.box[0])]
            taken.update(id(q) for q in row)
    out: dict[str, Value] = {}
    for p, fld, _ in sorted(labels, key=lambda t: (t[0].box[1], t[0].box[0])):
        if fld != "other" and fld not in out:
            out[fld] = values[id(p)]
    if "drug" in out and "sig" in out and out["drug"].label_box[1] > out["sig"].label_box[1]:
        del out["drug"]     # an "Rx" below the Sig is not the drug line (a checkbox row's "RF x", a footer)
    sig = out.get("sig")
    if sig is not None and sig.parts:
        # a wrapped sig: the unlabelled phrases on the next row down, starting under the value
        last = max((q for q, _ in sig.parts), key=lambda q: q.box[3])
        x_from = min(q.box[0] for q, _ in sig.parts) - 80
        nxt = [q for q in free if id(q) not in taken and last.box[3] <= q.box[1] < last.box[3] + 2.5 * last.h
               and q.box[0] >= x_from]
        if nxt:
            first = min(nxt, key=lambda q: q.box[1])
            row = sorted((q for q in nxt if _same_row(q, first)), key=lambda q: q.box[0])
            sig.parts += [(q, 0) for q in row]
            taken.update(id(q) for q in row)
    if "sig" in out and not (out.get("drug") and out["drug"].parts):
        # no Rx label (a red or missing one): the drug is the first free row between the patient block and Sig
        top = max((out[f].label_box[3] for f in ("patient", "dob", "allergies") if f in out), default=None)
        sig_top = out["sig"].label_box[1]
        if top is not None:
            rows = sorted((q for q in free if id(q) not in taken and top < q.cy < sig_top), key=lambda q: q.cy)
            if rows:
                row = sorted((q for q in rows if _same_row(q, rows[0])), key=lambda q: q.box[0])
                out["drug"] = Value("drug", row[0].box, [(q, 0) for q in row])
    return out


def value_text(v: Value | None) -> str:
    if v is None:
        return ""
    return " ".join(_peak_text(p.peaks[i:]) for p, i in v.parts).strip()


def value_confidence(v: Value | None) -> float:
    if v is None or not v.parts:
        return 0.0
    probs = [pr for p, i in v.parts for _, ch, pr in p.peaks[i:] if ch != R.SPACE]
    return min(probs, default=0.0)


def best_prescriber(phrases: list[Phrase]) -> tuple[str | None, float, float]:
    """(prescriber name, similarity, weakest character probability) of the phrase that best contains one."""
    from app.data.prescriptions.spec import PRESCRIBERS

    best = (None, 0.0, 0.0)
    for p in phrases:
        t = p.text
        for name, _ in PRESCRIBERS:
            n = len(name)
            for i in range(0, max(1, len(t) - n + 1)):
                r = difflib.SequenceMatcher(None, t[i:i + n].lower(), name.lower()).ratio()
                if r > best[1]:
                    best = (name, r, p.confidence)
    return best if best[1] >= 0.75 else (None, best[1], 0.0)


# ---------------------------------------------------------------- the whole page

@lru_cache(maxsize=1)
def layout_model() -> R.GlyphNet | None:
    return R.GlyphNet.load(MODEL_PATH) if MODEL_PATH.exists() else None


@lru_cache(maxsize=1)
def base_layout_model() -> R.GlyphNet | None:
    return R.GlyphNet.load(BASE_MODEL_PATH) if BASE_MODEL_PATH.exists() else None


def prepare_page(image):
    """(ink map, skew angle, phrase boxes): the part of read_layout_free that does not depend on the network, so
    two networks can read the same page without cutting it twice."""
    rgb, _ = canonical(image)
    ink, angle = ink_map(rgb)
    return ink, angle, phrase_boxes(ink)


def _strip_numbering(text: str) -> str:
    """"1) Metformin" and ") Metformin" (a line number whose digit was not read) -> "Metformin"."""
    return re.sub(r"^\s*[\(\[]?\d?[\)\].:]\s*", "", text)


def catalogue_strength(text: str, drug: str) -> str | None:
    """A strength whose "mg" was not read: the number right after the drug name ("Gabapentin 100m"), used only when
    it is one of the drug's catalogue strengths (rules.TABLET_STRENGTHS_MG)."""
    from app.ml.rx.rules import TABLET_STRENGTHS_MG

    for tok in text.split()[1:3]:
        m = re.fullmatch(r"(\d{1,4})[a-z]{0,2}", tok.lower())
        if m:
            n = int(m.group(1))
            return f"{n} mg" if n in TABLET_STRENGTHS_MG.get(drug, ()) else None
    return None


def clean_drug(text: str) -> str:
    """The first drug of the row, without its line number ("1)") and the word "tablet" (which the catalogue match
    could take for a drug name); a second drug after "+" is cut off so its strength is not read as the first's, and
    a name written as a scrawl (read as "~") is dropped, so it stays unreadable."""
    words = _strip_numbering(text).split("+")[0].split()
    words = [w for w in words if difflib.SequenceMatcher(None, w.lower(), "tablet").ratio() < 0.6]
    if words and "~" in words[0]:
        words = [w for w in words[1:] if re.search(r"\d", w) or w.lower().startswith("m")]
    return " ".join(words)


def read_layout_free(image, model: R.GlyphNet | None = None, page=None) -> R.Reading:
    """Read a page by its printed labels; the Reading has the same rows and fields as reader.read_image. `page` is
    prepare_page(image) when it was already computed."""
    from app.data.prescriptions.spec import REFERENCE_DATE, TIMES_PER_DAY
    from app.ml.rx.extract import parse_fields

    model = model or layout_model() or R.default_model()
    ink, angle, boxes = page if page is not None else prepare_page(image)
    phrases = read_phrases(ink, model, boxes)
    values = find_values(phrases)
    texts = {"header": "", "allergies": "", "date": "", "drug": "", "sig": "", "disp": "", "refills": ""}
    conf = dict.fromkeys(texts, 0.0)
    name, _, name_conf = best_prescriber(phrases)
    if name:
        texts["header"], conf["header"] = name, name_conf
    for fld in ("allergies", "drug", "sig", "disp", "refills"):
        v = values.get(fld)
        texts[fld], conf[fld] = value_text(v), value_confidence(v)
    texts["drug"] = clean_drug(texts["drug"])
    texts["disp"] = re.sub(r"^#?\s*(\d+)\s*$", r"\1 tablets", texts["disp"])   # a bare count, or "#60"
    rereads: list[str] = []
    first_date = None
    v = values.get("date")
    if v is not None and v.parts:
        raw = value_text(v)
        texts["date"], conf["date"] = R.clean_date(raw), value_confidence(v)
        p, i = v.parts[0]
        iso, date_conf = R.reread_date(p.peaks[i:], p.probs, model.classes, p.adv, REFERENCE_DATE,
                                       read=texts["date"], extended=True)
        if iso is not None:
            if iso != texts["date"]:
                first_date = texts["date"]
            texts["date"], conf["date"] = iso, date_conf
    if R.CLEAN_SIG:
        # a count glued to a word the reader did not read as "tablets" ("1tale"): split it off for parse_fields
        texts["sig"] = re.sub(r"\b(\d{1,2})([a-z]{3,})", r"\1 \2", R.clean_sig(texts["sig"]))
    if R.CLEAN_ALLERGIES:
        texts["allergies"] = R.clean_allergies(texts["allergies"])
    fields = parse_fields(R.compose(texts))
    if R.CHECK_DOSE and values.get("sig") is not None and len(values["sig"].parts) == 1:
        p, i = values["sig"].parts[0]
        sig_text, dose_conf = R.check_dose(p.peaks[i:], p.probs, model.classes, p.adv, fields.get("quantity"),
                                           TIMES_PER_DAY.get(fields.get("frequency") or ""))
        if sig_text is not None:
            texts["sig"] = R.clean_sig(sig_text)
            conf["sig"] = min(conf["sig"], dose_conf)
            fields = parse_fields(R.compose(texts))
            rereads.append("dose")
    if R.CLEAN_STRENGTH and values.get("drug") is not None and values["drug"].parts:
        p, i = values["drug"].parts[0]
        drug_text, strength_conf = R.clean_strength(p.peaks[i:], p.probs, model.classes, p.adv,
                                                    fields.get("drug_name"))
        if drug_text is not None and len(values["drug"].parts) == 1:
            texts["drug"] = clean_drug(drug_text)
            conf["drug"] = min(conf["drug"], strength_conf)
            fields = parse_fields(R.compose(texts))
    if fields.get("strength") is None and fields.get("drug_name"):
        fields["strength"] = catalogue_strength(texts["drug"], fields["drug_name"])
    if fields.get("prescriber") is None and name:
        fields["prescriber"] = name
    found = {f for f in values if f in ("date", "patient", "dob", "allergies", "drug", "sig", "disp", "refills")}
    # a row the rules need but nothing could be parsed from is worth no confidence (so such a page abstains)
    for row, fld in (("date", "date"), ("drug", "drug_name"), ("sig", "frequency"), ("allergies", "allergies")):
        if fields.get(fld) is None:
            conf[row] = 0.0
    rows = {k: {"text": texts[k], "confidence": conf[k]} for k in texts}
    field_conf = {f: (conf[r] if texts[r] else 0.0) for f, r in R.FIELD_ROWS.items()}
    return R.Reading(rows=rows, text=R.compose(texts), fields=fields, field_confidence=field_conf, angle=angle,
                     rereads=tuple(rereads), first_date=first_date, path="layout", labels_found=tuple(sorted(found)))
