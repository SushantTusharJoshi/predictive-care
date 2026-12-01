"""Trained field reader for the synthetic prescription forms (stage B2): a sliding-window character classifier.

Tesseract reads the handwriting-style values badly (13.6% of dates, B1), because every glyph is drawn with its own
size, angle and baseline and neighbours overlap. This reader skips line segmentation instead: it knows where each
value row sits on the form, cuts that row into a strip, and runs a small neural network (a one-hidden-layer MLP,
weights in reader_model.npz) on a window centred at every column. The network answers "which character is centred
here" or "none", so overlapping glyphs are still read one centre at a time. Peaks of the character probability
become the row text, and the text goes through the same parse_fields as the OCR path.

Per-row confidence is the weakest character's probability: one doubtful digit in a date makes the date doubtful.

After decoding, constrained re-reads fix what the peak picker gets wrong (docs/rx/reader.md): a strength that is not
one of the drug's catalogue strengths, a missing tablet count, a tablet count the quantity dispensed contradicts and
the whole date row are re-read from the same column probabilities (reread, check_dose, reread_date), and the sig
wording and allergy note are snapped to the form's vocabulary (clean_sig, clean_allergies).

Needs numpy and Pillow only (no Tesseract). train_reader.py builds the weights from generated images.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from app.ml.rx.extract import parse_fields

MODEL_PATH = Path(__file__).with_name("reader_model.npz")
YEAR_MODEL_PATH = Path(__file__).with_name("reader_year.npz")   # second opinion, used only for the year's last digit
FORM_SIZE = (1200, 900)   # app/data/prescriptions/render.py WIDTH, HEIGHT
STRIP_H = 32          # strip height after resizing, in pixels
WIN = 28              # window width, in strip pixels
TOP, BOTTOM = 0.30, 1.45   # row band above and below the write position, in multiples of the font size
PEAK_MIN = 0.5        # a column is a character centre when 1 - P(none) peaks above this
OVERLAP = 0.6         # two centres closer than this share of their mean advance are one character
MIN_SEP = 2.5         # ... or closer than this many strip pixels
SPACE_P = 0.3         # insert a space where P(space) between two characters reaches this (None: off)
CLEAN_DATES = True    # snap the date row to the form's date layouts (clean_date)
SPACE_GAP = None      # insert a space where a gap exceeds the advances plus this share of a space (None: off)
CLEAN_STRENGTH = True     # check the strength against the drug's catalogue strengths, re-read if off (clean_strength)
CLEAN_ALLERGIES = True    # snap the allergy row to the known notes and allergy terms (clean_allergies)
CLEAN_DOSE = True         # re-read a tablet count missing between "Take" and "tablets" (clean_dose)
CLEAN_SIG = True          # snap the sig row's route and frequency to the form's wordings (clean_sig)
REREAD_DATES = True       # re-read the date row as a real calendar date (reread_date)
FUTURE_YEARS = 5          # the re-read also considers dates after today, up to the end of today's year + this many
FUTURE_MARGIN = 2.0       # log-likelihood by which a date after today must beat the best date up to today
DATE_MIN_DIGITS = 4       # a row whose first read holds fewer digits is not re-read as a date (it is not a date)
DATE_KEEP_MARGIN = 1.0    # log-likelihood by which the re-read must beat a real date the peak picker read (None: off)
CHECK_DOSE = True         # re-read a tablet count that disagrees with the quantity dispensed (check_dose)
YEAR_SECOND_OPINION = True  # let the year model replace the year's last digit when it clearly disagrees (year_second_opinion)
YEAR_MARGIN = 0.3         # probability lead the year model needs over the digit as read
DOSE_QUANTITY_PRIOR = 5.0  # log-odds added to a tablet count that agrees with the quantity, in that re-read
REREAD_EPS = 1e-4         # probability floor inside the constrained re-read's logs
CATALOGUE_PRIOR = 5.0     # log-odds added to a catalogue strength against the digits as read, in the re-read
REREAD_MIN_P = 0.02       # a re-read strength is used only if its weakest digit reaches this probability
ALLERGY_NOTE_MIN = 0.6    # similarity for snapping the allergy row to a known note
ALLERGY_TERM_MIN = 0.8    # similarity for finding an allergy term inside the row
SIG_PHRASE_MIN = 0.6      # similarity for snapping the sig's route and frequency
NONE, SPACE, SCRIBBLE = "", " ", "~"


@dataclass(frozen=True)
class Row:
    name: str
    y: int        # the renderer's write position (app/data/prescriptions/render.py)
    size: int     # nominal font size of the values on this row
    x0: int       # first column of the value (after the printed caption)
    x1: int = 1150


# Values only, never the printed captions; x0 sits just after each caption.
ROWS = (
    Row("header", 146, 20, 52),
    Row("allergies", 286, 28, 200),
    Row("date", 331, 28, 200),
    Row("drug", 420, 36, 188),
    Row("sig", 500, 32, 250),
    Row("disp", 570, 32, 268),
    Row("refills", 630, 32, 290),
)
ROW_BY_NAME = {r.name: r for r in ROWS}
# Rows each classification-relevant field is read from
FIELD_ROWS = {"drug_name": "drug", "strength": "drug", "dose": "sig", "route": "sig", "frequency": "sig",
              "quantity": "disp", "refills": "refills", "prescriber": "header", "date": "date",
              "allergies": "allergies"}
DECISION_ROWS = ("allergies", "date", "drug", "sig")


# ---------------------------------------------------------------- image to strips

def load_rgb(image):
    from PIL import Image

    if isinstance(image, (bytes, bytearray)):
        image = io.BytesIO(image)
    if isinstance(image, (str, Path, io.BytesIO)):
        with Image.open(image) as im:
            return im.convert("RGB")
    return image.convert("RGB")


def normalized_ink(image, angle: float | None = None):
    """Deskewed ink map in [0, 1] (0 paper, 1 darkest ink) from the red channel, and the skew angle used.

    The red channel drops the red banner, watermark and stamp, as in extract.preprocess. Ink and paper levels come
    from percentiles, so low-contrast scans are stretched back to the full range.
    """
    import numpy as np
    from PIL import Image

    from app.ml.rx.extract import estimate_skew

    rgb = load_rgb(image)
    if rgb.size != FORM_SIZE:   # the rows are at the form's positions; other sizes are scaled to it
        rgb = rgb.resize(FORM_SIZE, Image.BILINEAR)
    red = rgb.getchannel("R")
    if angle is None:
        lo, hi = red.getextrema()
        angle = estimate_skew(np.asarray(red)) if hi > lo else 0.0   # a blank image has nothing to align
    if angle:
        red = red.rotate(-angle, resample=Image.BICUBIC, fillcolor=255, expand=False)
    arr = np.asarray(red, dtype=np.float32)
    paper, ink = np.percentile(arr, 90), np.percentile(arr, 0.5)
    return np.clip((paper - arr) / max(paper - ink, 1.0), 0.0, 1.0), angle


def row_strip(ink, row: Row):
    """The row's band, resized to STRIP_H pixels high; returns (strip, scale from image to strip pixels)."""
    import numpy as np
    from PIL import Image

    top, bottom = round(row.y - TOP * row.size), round(row.y + BOTTOM * row.size)
    band = ink[max(top, 0):bottom, row.x0:row.x1]
    scale = STRIP_H / (bottom - top)
    width = max(WIN, round(band.shape[1] * scale))
    strip = np.asarray(Image.fromarray(band).resize((width, STRIP_H), Image.BILINEAR), dtype=np.float32)
    return strip, scale


def windows(strip, centers=None):
    """Feature rows: the WIN-wide window centred on each column (or on the given columns), flattened."""
    import numpy as np

    pad = WIN // 2
    padded = np.pad(strip, ((0, 0), (pad, pad)))
    cols = np.arange(strip.shape[1]) if centers is None else np.asarray(centers, dtype=int)
    view = np.lib.stride_tricks.sliding_window_view(padded, WIN, axis=1)  # (H, W, WIN)
    return view[:, cols, :].transpose(1, 0, 2).reshape(len(cols), STRIP_H * WIN)


# ---------------------------------------------------------------- the network (numpy forward pass)

class GlyphNet:
    """A one-hidden-layer MLP trained with scikit-learn and stored as plain arrays (no pickle)."""

    def __init__(self, weights: list, biases: list, classes: list[str], meta: dict | None = None):
        self.weights, self.biases, self.classes = weights, biases, classes
        self.meta = meta or {}
        self.none_index = classes.index(NONE)

    @classmethod
    def load(cls, path: Path = MODEL_PATH) -> GlyphNet:
        import json

        import numpy as np

        with np.load(path, allow_pickle=False) as z:
            n = int(z["n_layers"])
            weights = [z[f"w{i}"].astype(np.float32) for i in range(n)]
            biases = [z[f"b{i}"].astype(np.float32) for i in range(n)]
            classes = json.loads(str(z["classes"]))
            meta = json.loads(str(z["meta"]))
        return cls(weights, biases, classes, meta)

    def save(self, path: Path) -> None:
        import json

        import numpy as np

        arrays = {f"w{i}": w.astype(np.float16) for i, w in enumerate(self.weights)}
        arrays.update({f"b{i}": b.astype(np.float32) for i, b in enumerate(self.biases)})
        np.savez_compressed(path, n_layers=len(self.weights), classes=json.dumps(self.classes),
                            meta=json.dumps(self.meta, sort_keys=True), **arrays)

    def predict_proba(self, x):
        import numpy as np

        h = np.asarray(x, dtype=np.float32)
        for i, (w, b) in enumerate(zip(self.weights, self.biases, strict=True)):
            h = h @ w + b
            if i < len(self.weights) - 1:
                np.maximum(h, 0.0, out=h)
        h -= h.max(axis=1, keepdims=True)
        np.exp(h, out=h)
        return h / h.sum(axis=1, keepdims=True)


@lru_cache(maxsize=1)
def default_model() -> GlyphNet:
    return GlyphNet.load(MODEL_PATH)


def model_available(path: Path = MODEL_PATH) -> bool:
    return path.exists()


# ---------------------------------------------------------------- decoding

def char_advances(classes: list[str], row: Row, scale: float):
    """Expected advance of each class on this row, in strip pixels (the renderer's mean jitter is 0.93)."""
    import numpy as np
    from PIL import ImageFont

    font = ImageFont.load_default(size=row.size)
    adv = []
    for ch in classes:
        if ch == NONE:
            adv.append(0.0)
        elif ch == SCRIBBLE:
            adv.append(30.0)            # the dose scribble is traced as one "~" every 30 px
        elif ch == SPACE:
            adv.append(font.getlength(" ") * 1.15)
        else:
            adv.append(font.getlength(ch) * 0.93)
    return np.asarray(adv) * scale


def decode(probs, classes: list[str], none_index: int, adv) -> tuple[str, float, list[tuple[int, str, float]]]:
    """Row text, the weakest character's probability, and the (column, char, prob) of each character read.

    Peaks of P(character centre) = 1 - P(none), strongest first. A peak is dropped when it sits closer to an
    accepted one than their glyphs could (OVERLAP of their mean half advances), so a wide glyph is read once.
    A space goes in where the gap between two characters is wider than their advances plus half a space, even if
    the network did not mark it.
    """
    import numpy as np

    is_char = 1.0 - probs[:, none_index]
    chars = probs.copy()
    chars[:, none_index] = -1.0
    best = chars.argmax(axis=1)
    accepted: list[tuple[int, int, float]] = []
    for c in np.argsort(-is_char, kind="stable"):
        if is_char[c] < PEAK_MIN:
            break
        k = int(best[c])
        if any(abs(c - c2) < max(MIN_SEP, OVERLAP * (adv[k] + adv[k2]) / 2) for c2, k2, _ in accepted):
            continue
        accepted.append((int(c), k, float(probs[c, k])))
    accepted.sort()
    space = classes.index(SPACE) if SPACE in classes else None
    peaks: list[tuple[int, str, float]] = []
    for i, (c, k, p) in enumerate(accepted):
        if i and space is not None and k != space and accepted[i - 1][1] != space:
            c0, k0, _ = accepted[i - 1]
            between = probs[c0 + 1:c, space]
            if (SPACE_P is not None and between.size and between.max() >= SPACE_P) or (
                    SPACE_GAP is not None and c - c0 > (adv[k0] + adv[k]) / 2 + SPACE_GAP * adv[space]):
                peaks.append(((c + c0) // 2, SPACE, 1.0))
        peaks.append((c, classes[k], p))
    text = " ".join("".join(ch for _, ch, _ in peaks).split())
    conf = min((p for _, ch, p in peaks if ch != SPACE), default=0.0)
    return text, conf, peaks


@dataclass
class Reading:
    rows: dict          # row name -> {"text", "confidence"}
    text: str           # the rows assembled as a form, for parse_fields
    fields: dict
    field_confidence: dict
    angle: float
    # fields the rules use whose value came from a constrained re-read rather than the first (peak) read:
    # "date" when the date re-read disagreed with the first read, "dose" and "strength" when a re-read replaced them
    rereads: tuple[str, ...] = ()
    first_date: str | None = None   # the date row's first read (after clean_date), kept when the re-read differs
    path: str = "fixed"             # "fixed": this module's row positions; "layout": rows found by label (layout.py)
    labels_found: tuple[str, ...] = ()   # layout path: the fields whose printed label was found
    page_found: bool = False        # the paper was found in a photo and straightened (page.py)
    # layout path: which network's reading this is ("base": reader_layout_base.npz, "fonts": reader_layout.npz) and
    # the other network's fields on the same page, so a field both read the same way can count as read
    layout_model: str = ""
    second_fields: dict | None = None

    @property
    def form_found(self) -> bool:
        """Fixed path: the form's printed header names one of its prescribers (read on every validation and test
        image). Layout path: at least layout.MIN_LABELS printed labels were found."""
        if self.path == "layout":
            from app.ml.rx.layout import MIN_LABELS

            return len(self.labels_found) >= MIN_LABELS
        return self.fields.get("prescriber") is not None

    @property
    def confidence(self) -> float:
        """The weakest of the rows the rules depend on (allergies, date, drug, sig); 0 when the form's printed
        header is not found, so an image that is not this form abstains instead of being read as one."""
        if not self.form_found:
            return 0.0
        return min(self.rows[r]["confidence"] for r in DECISION_ROWS)


MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def clean_date(text: str) -> str:
    """The date row as an ISO date when it fits one of the form's three layouts, else the text unchanged.

    The renderer writes MM/DD/YYYY, "Mon DD, YYYY" or YYYY-MM-DD (strftime, zero padded), so a numeric date has
    exactly 8 digits and a month-name date 6. Spaces the reader put inside the date are ignored, a letter is read
    as the digit it resembles (extract.DIGIT_FIX) or, failing that, as a separator, and a month name is snapped to
    the single closest abbreviation. Anything that is not a real calendar date stays as read, so the rules see
    an unreadable date rather than a guessed one.
    """
    import difflib
    import re
    from datetime import date

    from app.ml.rx.extract import DIGIT_FIX

    flat = text.replace(" ", "")
    if not flat:
        return text

    def digit_options(part: str) -> list[str]:
        return [re.sub(r"\D", "", part.translate(DIGIT_FIX)), re.sub(r"\D", "", part)]

    try:
        if flat[0].isalpha():
            letters = [i for i, ch in enumerate(flat[:5]) if ch.isalpha()]
            word, rest = flat[:letters[-1] + 1].lower().replace("0", "o"), flat[letters[-1] + 1:]
            scores = sorted(((difflib.SequenceMatcher(None, word, m).ratio(), m) for m in MONTHS), reverse=True)
            if scores[0][0] < 0.5 or scores[0][0] == scores[1][0]:
                return text
            for digits in digit_options(rest):
                if len(digits) == 6:
                    return date(int(digits[2:]), MONTHS.index(scores[0][1]) + 1, int(digits[:2])).isoformat()
            return text
        for digits in digit_options(flat):
            if len(digits) == 8:
                if "-" in flat and digits.startswith("20"):
                    return date(int(digits[:4]), int(digits[4:6]), int(digits[6:])).isoformat()
                return date(int(digits[4:]), int(digits[:2]), int(digits[2:4])).isoformat()
    except ValueError:
        return text
    return text


# ---------------------------------------------------------------- constrained re-reads

def _strength_span(peaks: list[tuple[int, str, float]]) -> tuple[int, int] | None:
    """(index of the drug name's last letter, index of the "m" of "mg") in the drug row's peaks, or None.

    The "m" is the first one followed within two characters by a g (or the q / 9 it is misread as); the drug name
    ends at the last letter before it. Whatever lies between is the strength.
    """
    chars = [ch for _, ch, _ in peaks]
    for j, ch in enumerate(chars):
        if ch == "m" and any(c in "gq9" for c in chars[j + 1:j + 3]):
            i = next((i for i in range(j - 1, -1, -1) if chars[i].isalpha()), None)
            return (i, j) if i is not None else None
    return None


def reread(probs, classes: list[str], adv, lo: int, hi: int, candidates: list[str]) -> list[tuple[float, str, float]]:
    """Score each candidate string as the text between strip columns lo and hi, best first.

    A constrained Viterbi read with the network's own column probabilities: the candidate's characters are placed
    at increasing columns, consecutive centres between 0.55 and 1.5 of their mean advance apart (the renderer's
    handwriting jitter), and a placement scores log P(char | column) for each character plus log P(none or space)
    for every column no character claims (a character claims its centre plus or minus 2 columns, as in training).
    So a candidate that leaves a digit-shaped peak unexplained pays for it, and one that invents a digit where the
    network sees paper pays too: the number of digits is decided by the same probabilities as their values.
    Returns (score, candidate, weakest character probability in the best placement).
    """
    idx = {c: i for i, c in enumerate(classes)}
    out = []
    for cand in candidates:
        if any(ch not in idx for ch in cand):
            continue
        placed = place(probs, classes, adv, lo, hi, [(ch,) for ch in cand])
        if placed is None:
            continue
        score, pos, chars = placed
        out.append((score, cand, min(float(probs[q, idx[ch]]) for q, ch in zip(pos, chars, strict=True))))
    return sorted(out, reverse=True)


def place(probs, classes: list[str], adv, lo: int, hi: int, slots: list[tuple[str, ...]]):
    """The constrained Viterbi under `reread`, for a sequence of slots that each allow a set of characters.

    Each slot takes its most probable allowed character at the column it is placed on. Returns (score, strip column
    of each slot, character of each slot), or None when the slots do not fit between lo and hi.
    """
    import numpy as np

    idx = {c: i for i, c in enumerate(classes)}
    width = probs.shape[0]
    lo, hi = max(lo, 0), min(hi, width - 1)
    if hi < lo or not slots:
        return None
    background = probs[:, idx[NONE]] + (probs[:, idx[SPACE]] if SPACE in idx else 0.0)
    log_bg = np.log(np.clip(background, REREAD_EPS, 1.0))
    padded = np.pad(log_bg, 2)
    zone = sum(padded[2 + d:2 + d + width] for d in range(-2, 3))   # background a centre takes over
    cols = np.arange(lo, hi + 1)
    logp = np.log(np.clip(probs[cols], REREAD_EPS, 1.0))
    choice, gains, advs = [], [], []
    for slot in slots:
        ks = [idx[ch] for ch in slot]
        k = np.asarray(ks)[np.argmax(logp[:, ks], axis=1)]
        choice.append(k)
        gains.append(logp[np.arange(len(cols)), k] - zone[cols])
        advs.append(float(np.mean([adv[q] for q in ks])))
    best, backs = gains[0].copy(), []
    for i in range(1, len(slots)):
        a = (advs[i - 1] + advs[i]) / 2
        gmin, gmax = max(5, int(round(0.55 * a))), max(6, int(round(1.5 * a)))
        # new[j] = max(best[j - gmax .. j - gmin]) + gains[i][j]
        view = np.lib.stride_tricks.sliding_window_view(np.concatenate([np.full(gmax, -np.inf), best]),
                                                        gmax - gmin + 1)[:len(cols)]
        k = view.argmax(axis=1)
        arg = np.maximum(np.arange(len(cols)) - gmax + k, 0)
        best = view[np.arange(len(cols)), k] + gains[i]
        backs.append(arg)
    j = int(np.argmax(best))
    if not np.isfinite(best[j]):
        return None
    pos = [j]
    for arg in reversed(backs):
        pos.append(int(arg[pos[-1]]))
    pos.reverse()
    return (float(best[j]), [int(cols[q]) for q in pos],
            [classes[int(choice[i][q])] for i, q in enumerate(pos)])


def _strength_digits(peaks) -> str | None:
    """The digits the peak picker read between the drug name and "mg", or None when there is no such span."""
    span = _strength_span(peaks)
    if span is None:
        return None
    return "".join(ch for _, ch, _ in peaks[span[0] + 1:span[1]] if ch.isdigit())


def clean_strength(peaks, probs, classes: list[str], adv, drug: str | None) -> tuple[str | None, float | None]:
    """The drug row with its strength checked against the drug's tablet strengths, and the strength's confidence.

    The strength is the digits between the drug name and "mg" (spaces and stray marks inside it dropped, so
    "50 0" is 500). When those digits are one of the drug's strengths in the app's synthetic medication catalogue
    (rules.TABLET_STRENGTHS_MG, from app/data/prescriptions/spec.py; illustrative, not clinical data) the read
    stands. When they are not ("30 mg" for a drug made only in 100 and 300 mg, usually a zero the peak picker
    merged into its neighbour), the span is re-read with `reread` constrained to that drug's strengths, and the
    best one is used if its weakest digit has probability at least REREAD_MIN_P. Below that the network does not
    see the digits a catalogue strength needs, so the read is left as it was rather than replaced by a guess.
    Returns (row text, the strength's weakest character probability), or (None, None) when there is nothing to
    check (no drug, no "mg", or a drug outside the catalogue).
    """
    from app.ml.rx.rules import TABLET_STRENGTHS_MG

    if drug not in TABLET_STRENGTHS_MG:
        return None, None
    span = _strength_span(peaks)
    if span is None:
        return None, None
    i, j = span
    chars = [ch for _, ch, _ in peaks]
    inside = peaks[i + 1:j]
    digits = _strength_digits(peaks)
    valid = [str(s) for s in TABLET_STRENGTHS_MG[drug]]
    if digits in valid:
        conf = min((p for _, ch, p in inside if ch.isdigit()), default=None)
        strength = digits
    else:
        half = lambda k: adv[classes.index(chars[k])] / 2 if chars[k] in classes else 0.0  # noqa: E731
        lo, hi = int(peaks[i][0] + half(i)) + 1, int(peaks[j][0] - half(j)) - 1
        # the digits as read compete with the catalogue strengths: a strength really written off the catalogue
        # ("400 mg" for a drug made in 10, 20 and 40 mg) keeps its read instead of becoming the nearest one
        scored = reread(probs, classes, adv, lo, hi, valid + ([digits] if digits else []))
        scored = sorted(((sc + CATALOGUE_PRIOR * (c in valid), c, w) for sc, c, w in scored), reverse=True)
        if not scored or scored[0][1] not in valid or scored[0][2] < REREAD_MIN_P:
            return None, None
        strength, conf = scored[0][1], scored[0][2]
    text = "".join(chars[:i + 1]) + f" {strength} " + "".join(chars[j:])
    return " ".join(text.split()), conf


DIGITS = tuple("0123456789")


@lru_cache(maxsize=2)
def _date_templates(extended: bool = False) -> tuple[tuple[str, list], ...]:
    """(layout, slots) for the form's three date layouts; a digit slot is DIGITS, spaces are not slots.

    MM/DD/YYYY and YYYY-MM-DD, and "Mon DD, YYYY" once per month name (so the month is one of twelve words).
    `extended` adds the other layouts' formats (app/data/prescriptions/layouts.py), for the layout-free reader
    only: M/D/YY with one or two digits for the month and the day ("short12" is one month digit, two day digits) and
    DD-Mon-YYYY once per month name ("dmy-" + the month).
    """
    d = DIGITS
    templates = [("mdy", [d, d, ("/",), d, d, ("/",), ("2",), ("0",), d, d]),
                 ("iso", [("2",), ("0",), d, d, ("-",), d, d, ("-",), d, d])]
    for m in MONTHS:
        word = m.capitalize()
        templates.append((m, [(ch,) for ch in word] + [d, d, (",",), ("2",), ("0",), d, d]))
    if extended:
        for nm in (1, 2):
            for nd in (1, 2):
                templates.append((f"short{nm}{nd}", [d] * nm + [("/",)] + [d] * nd + [("/",), d, d]))
        for m in MONTHS:
            templates.append((f"dmy-{m}", [d, d, ("-",)] + [(ch,) for ch in m.capitalize()] +
                              [("-",), ("2",), ("0",), d, d]))
    return tuple(templates)


@lru_cache(maxsize=16)
def _date_digits(layout: str, today) -> tuple[tuple, object]:
    """Every real date from 2000-01-01 to the end of today's year + FUTURE_YEARS in this layout, oldest first, and
    the digits it is written with (one row each)."""
    from datetime import date, timedelta

    import numpy as np

    start, end = date(2000, 1, 1), date(today.year + FUTURE_YEARS, 12, 31)
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    if layout.startswith("short"):   # M/D/YY: the month and day digits as written, then the year's last two
        nm, nd = int(layout[5]), int(layout[6])
        pool = tuple(dd for dd in days if len(str(dd.month)) == nm and len(str(dd.day)) == nd)
        return pool, np.array([[int(ch) for ch in f"{dd.month}{dd.day}{dd.year % 100:02d}"] for dd in pool])
    month = layout[4:] if layout.startswith("dmy-") else layout
    fmt = {"mdy": "%m%d%Y", "iso": "%Y%m%d"}.get(layout, "%d%Y")
    pool = tuple(dd for dd in days if layout in ("mdy", "iso") or MONTHS[dd.month - 1] == month)
    return pool, np.array([[int(ch) for ch in dd.strftime(fmt)] for dd in pool])


def reread_date(peaks, probs, classes: list[str], adv, today, read: str | None = None,
                extended: bool = False) -> tuple[str | None, float | None]:
    """See _reread_date; returns (ISO date, weakest digit probability)."""
    return _reread_date(peaks, probs, classes, adv, today, read, extended)[:2]


def _reread_date(peaks, probs, classes: list[str], adv, today, read: str | None = None, extended: bool = False):
    """The date row re-read as a real calendar date, and its weakest digit's probability.

    The renderer writes the date in one of three layouts (MM/DD/YYYY, "Mon DD, YYYY", YYYY-MM-DD). Each layout is
    placed on the row with `place` (a digit slot takes its most probable digit at the column it is placed on),
    and the layout with the best score is kept. With the slots' columns fixed, every real date from 2000-01-01 to
    `today` written in that layout is scored by the network's probabilities of its digits at those columns, and
    the best one is the reading. Two things change against the peak picker: a digit is read at the column the
    whole date's placement gives it, not at the strongest peak (a "5" overlapping the "2" before it peaks over the
    "2" and reads as "6"), and impossible readings are out of the race (a day "39", a month "00", a year "2096").
    A date after `today` (up to the end of today's year + FUTURE_YEARS) is read when the pixels say so clearly: it
    must beat the best date up to today by FUTURE_MARGIN in summed log probability, so a doubtful digit does not
    turn a recent date into a future one. The rules then flag it as dated in the future (rules.classify_rules).
    There is no other prior on how old a date is. When the peak picker's own read (`read`, ISO) is one of those dates and
    the re-read's best beats it by less than DATE_KEEP_MARGIN in summed log probability at the same columns, the
    read is kept: the re-read overrides a real date only when the probabilities clearly disagree with it.
    Returns (ISO date, weakest digit probability, layout, strip column of each digit), or Nones for an empty row,
    one too short for any layout, or one whose first read holds fewer than DATE_MIN_DIGITS digits (scribbles or
    the wrong part of a photo: there is no date there to re-read).
    """
    import numpy as np

    chars = [(c, ch) for c, ch, _ in peaks if ch != SPACE]
    if not chars or sum(ch.isdigit() for _, ch in chars) < DATE_MIN_DIGITS:
        return None, None, None, None
    idx = {c: i for i, c in enumerate(classes)}
    half = lambda ch: adv[idx[ch]] / 2 if ch in idx else 0.0  # noqa: E731
    lo, hi = int(chars[0][0] - half(chars[0][1])) - 2, int(chars[-1][0] + half(chars[-1][1])) + 2
    best = None
    for layout, slots in _date_templates(extended):
        placed = place(probs, classes, adv, lo, hi, slots)
        if placed is not None and (best is None or placed[0] > best[0]):
            best = (placed[0], layout, placed[1])
    if best is None:
        return None, None, None, None
    _, layout, cols = best
    digit_cols = [c for c, slot in zip(cols, dict(_date_templates(extended))[layout], strict=True) if slot[0].isdigit()]
    logp = np.log(np.clip(probs[np.ix_(digit_cols, [idx[d] for d in DIGITS])], REREAD_EPS, 1.0))
    pool, digits = _date_digits(layout, today)
    scores = logp[np.arange(len(digit_cols)), digits].sum(axis=1)
    k = int(np.argmax(scores))
    if pool[k] > today:
        past = _n_past(layout, today)
        if past and FUTURE_MARGIN is not None and scores[k] - scores[:past].max() < FUTURE_MARGIN:
            k = int(np.argmax(scores[:past]))
    if read is not None and DATE_KEEP_MARGIN is not None and read != pool[k].isoformat():
        j = next((j for j, d in enumerate(pool) if d.isoformat() == read), None)
        # only a read up to today is kept this way; a date after today has to pass FUTURE_MARGIN above
        if j is not None and pool[j] <= today and scores[k] - scores[j] < DATE_KEEP_MARGIN:
            k = j
    weakest = float(np.exp(logp[np.arange(len(digit_cols)), digits[k]].min()))
    return pool[k].isoformat(), weakest, layout, digit_cols


@lru_cache(maxsize=16)
def _n_past(layout: str, today) -> int:
    """How many dates of _date_digits(layout, today) are no later than today (they come first)."""
    return sum(d <= today for d in _date_digits(layout, today)[0])


@lru_cache(maxsize=1)
def year_model() -> GlyphNet | None:
    return GlyphNet.load(YEAR_MODEL_PATH) if YEAR_MODEL_PATH.exists() else None


def year_second_opinion(iso: str, layout: str, digit_cols: list[int], probs2, classes2: list[str], today,
                        margin: float = YEAR_MARGIN) -> tuple[str, float] | None:
    """The date with its year's last digit replaced by the year model's reading, or None to keep it.

    The year model (`reader_year.npz`, the same network retrained with extra expired forms, docs/rx/reader.md "Year
    misreads") is asked only about the column the date re-read placed the year's last digit on. It replaces that
    digit when its probability for another digit leads the digit as read by at least `margin` and the new date is a
    real date no later than `today`. Nothing else on the form is read by it, so no other field can change.
    """
    from datetime import date

    k = 3 if layout == "iso" else len(digit_cols) - 1   # the year ends the date except in YYYY-MM-DD
    p = probs2[digit_cols[k]]
    idx = {c: i for i, c in enumerate(classes2)}
    d = date.fromisoformat(iso)
    now = p[idx[iso[3]]]
    options = []
    for ch in DIGITS:
        try:
            alt = d.replace(year=d.year - d.year % 10 + int(ch))
        except ValueError:
            continue
        if ch != iso[3] and date(2000, 1, 1) <= alt <= today:
            options.append((float(p[idx[ch]]), alt))
    if not options:
        return None
    best, alt = max(options)
    return (alt.isoformat(), best) if best - now >= margin else None


DOSE_CANDIDATES = tuple(str(n) for n in range(1, 13))   # the tablet counts parse_fields accepts


def clean_dose(peaks, probs, classes: list[str], adv) -> tuple[str | None, float | None]:
    """The sig row with a tablet count re-read where "Take" is followed directly by "tablet(s)", and the count's
    probability; (None, None) when there is no such gap or the re-read is too weak.

    A count the peak picker missed ("Take tablets by mouth") is re-read between the two words with `reread`,
    constrained to 1 to 12, and used if its probability reaches REREAD_MIN_P. Only that gap is re-read: an
    illegible dose (a scribble, read as "~") has no "tablet" after it and stays illegible.
    """
    chars = [ch for _, ch, _ in peaks]
    first = next((i for i, ch in enumerate(chars) if ch.isalpha()), None)
    if first is None:
        return None, None
    end = first
    while end + 1 < len(chars) and chars[end + 1].isalpha():
        end += 1
    k = next((k for k in range(end + 1, len(chars)) if chars[k] in "tT" and "b" in chars[k + 1:k + 4]), None)
    if k is None or any(ch.isdigit() or ch == SCRIBBLE or ch.isalpha() for ch in chars[end + 1:k]):
        return None, None
    half = lambda q: adv[classes.index(chars[q])] / 2 if chars[q] in classes else 0.0  # noqa: E731
    scored = reread(probs, classes, adv, int(peaks[end][0] + half(end)) + 1, int(peaks[k][0] - half(k)) - 1,
                    list(DOSE_CANDIDATES))
    if not scored or scored[0][2] < REREAD_MIN_P:
        return None, None
    return " ".join(("".join(chars[:end + 1]) + f" {scored[0][1]} " + "".join(chars[k:])).split()), scored[0][2]


@lru_cache(maxsize=1)
def supply_days() -> tuple[int, ...]:
    """The days-supply lengths of the app's synthetic medication catalogue (app/data/ingest_synthea.py)."""
    from app.data.prescriptions.spec import load_catalogue

    return tuple(sorted(load_catalogue()["supply_days"]))


def check_dose(peaks, probs, classes: list[str], adv, quantity: int | None,
               times: int | None) -> tuple[str | None, float | None]:
    """The sig row with its tablet count re-read when it disagrees with the quantity dispensed, and its probability.

    The form does not print a days supply, but the quantity is tablets x times a day x a days supply from the
    catalogue (supply_days: 30, 60 or 90). When the count read between "Take" and "tablet(s)" (or a letter or a gap
    there) gives no catalogue supply with the quantity read, the gap is re-read with `reread` over 1 to 12; the
    counts that do give one get a prior of DOSE_QUANTITY_PRIOR in log-odds, and the result is used only if it is
    one of them and its probability reaches REREAD_MIN_P. So a "7" read as "2" (1260 tablets twice a day) is
    re-read as 7, while a count the network reads clearly stays as read even when the quantity was misread.
    (None, None) when there is nothing to check: no quantity or frequency, a count that agrees, or a scribble.
    """
    if quantity is None or times is None:
        return None, None
    consistent = [str(n) for n in range(1, 13) if quantity % (n * times) == 0 and quantity // (n * times) in
                  supply_days()]
    chars = [ch for _, ch, _ in peaks]
    first = next((i for i, ch in enumerate(chars) if ch.isalpha()), None)
    if first is None or not consistent:
        return None, None
    end = first
    while end + 1 < len(chars) and chars[end + 1].isalpha():
        end += 1
    k = next((k for k in range(end + 1, len(chars)) if chars[k] in "tT" and "b" in chars[k + 1:k + 4]), None)
    if k is None or SCRIBBLE in chars[end + 1:k]:
        return None, None
    between = [ch for ch in chars[end + 1:k] if ch != SPACE]
    if "".join(between) in consistent:
        return None, None
    half = lambda q: adv[classes.index(chars[q])] / 2 if chars[q] in classes else 0.0  # noqa: E731
    lo = int(peaks[end][0] + half(end)) + 1
    hi = int(peaks[k][0] - half(k)) - 1
    scored = reread(probs, classes, adv, lo, hi, list(DOSE_CANDIDATES))
    scored = sorted(((sc + DOSE_QUANTITY_PRIOR * (c in consistent), c, w) for sc, c, w in scored), reverse=True)
    if not scored or scored[0][1] not in consistent or scored[0][2] < REREAD_MIN_P:
        return None, None
    return " ".join(("".join(chars[:end + 1]) + f" {scored[0][1]} " + "".join(chars[k:])).split()), scored[0][2]


def _compact(text: str) -> str:
    return "".join(text.lower().split())


@lru_cache(maxsize=1)
def allergy_notes() -> tuple[str, ...]:
    """The allergy notes the generator writes: the drug-class conflicts and the harmless ones (spec.py)."""
    from app.data.prescriptions.spec import ALLERGY_CONFLICTS, SAFE_ALLERGIES

    return tuple(sorted(set(ALLERGY_CONFLICTS.values()) | set(SAFE_ALLERGIES)))


@lru_cache(maxsize=1)
def allergy_terms() -> tuple[str, ...]:
    """Every allergy word the rules match against a drug (rules.ALLERGY_TERMS), longest first."""
    from app.ml.rx.rules import ALLERGY_TERMS

    return tuple(sorted({t for terms in ALLERGY_TERMS.values() for t in terms}, key=lambda t: (-len(t), t)))


def clean_allergies(text: str) -> str:
    """The allergy row snapped to the closest known allergy note, or with the allergy terms it contains spelled out.

    1. The whole row against the generator's notes (allergy_notes), spaces ignored: the single closest note with
       a similarity of at least ALLERGY_NOTE_MIN replaces the read ("AC inhibltors (angbedera)" -> "ACE inhibitors
       (angioedema)").
    2. Then each allergy term of the rules (allergy_terms, 5 letters or more) is looked for as a near match
       (ALLERGY_TERM_MIN) anywhere in the read row, and the terms found that step 1 did not already give are
       appended, so the rules' drug-class check sees them. A note listing two allergies therefore never loses
       the second one to the snap. A short term (ARB, PPI, ACEI) is matched only exactly, by the rules, since a near miss of three
       letters is any word.
    Text that matches nothing is returned unchanged.
    """
    import difflib

    flat = _compact(text)
    if not flat:
        return text
    scores = sorted(((difflib.SequenceMatcher(None, flat, _compact(n)).ratio(), n) for n in allergy_notes()),
                    reverse=True)
    out = scores[0][1] if scores[0][0] >= ALLERGY_NOTE_MIN and scores[0][0] > scores[1][0] else text
    found = []
    for term in allergy_terms():
        t = term.replace(" ", "").replace("-", "")
        if len(t) < 5:
            continue
        if any(t in f.replace(" ", "").replace("-", "") for f in found) or t in _compact(out).replace("-", ""):
            continue   # already given by the snap or by a longer term
        for k in range(max(1, len(flat) - len(t) + 1)):
            for w in (len(t) - 1, len(t), len(t) + 1):
                if difflib.SequenceMatcher(None, flat[k:k + w], t).ratio() >= ALLERGY_TERM_MIN:
                    found.append(term)
                    break
            else:
                continue
            break
    return f"{out} ({'; '.join(found)})" if found else out


@lru_cache(maxsize=1)
def sig_phrases() -> tuple[tuple[str, str], ...]:
    """(compact phrase, phrase) for every route + frequency wording the form uses (render.ROUTE_TEXT, FREQ_TEXT)."""
    from app.data.prescriptions.render import FREQ_TEXT, ROUTE_TEXT

    phrases = [f"{r} {f}" for rs in ROUTE_TEXT.values() for r in rs for fs in FREQ_TEXT.values() for f in fs]
    return tuple((_compact(p), p) for p in phrases)


def clean_sig(text: str) -> str:
    """The sig row with its route and frequency snapped to the form's wordings, and "7tablets" split.

    The form writes "Take <dose> <route> <frequency>", the route and frequency from fixed wordings ("orally",
    "by mouth", "PO"; "twice daily", "BID", "two times a day", ...). The last one to five words of the read are
    compared with every route + frequency wording (spaces ignored); the single closest with a similarity of at
    least SIG_PHRASE_MIN replaces them ("twioe daily" -> "twice daily", "BD" -> "BID"). The dose words before
    them are kept as read: a digit glued to "tablets" is split off, and an illegible dose stays illegible.
    """
    import difflib
    import re

    words = text.split()
    if len(words) < 2:
        return text
    best = (0.0, None, None)
    ties = False
    for n in range(1, min(5, len(words) - 1) + 1):
        tail = _compact(" ".join(words[-n:]))
        for flat, phrase in sig_phrases():
            r = difflib.SequenceMatcher(None, tail, flat).ratio()
            if r > best[0]:
                best, ties = (r, n, phrase), False
            elif r == best[0] and phrase != best[2]:
                ties = True
    head = words
    if best[0] >= SIG_PHRASE_MIN and not ties:
        head = words[:-best[1]] + [best[2]]
    # the row always starts with the printed-by-hand word "Take" ("Taike", "1ake", "Talk e")
    n = 2 if len(head) > 3 and head[1].isalpha() and len(head[1]) <= 2 else 1   # a split word: "Talk e"
    if len(head) > n and difflib.SequenceMatcher(None, _compact("".join(head[:n])), "take").ratio() >= 0.75:
        head = ["Take"] + head[n:]
    out = " ".join(head)
    return re.sub(r"\b(\d+)(t\w*b\w*)", r"\1 \2", out)


def compose(rows: dict[str, str]) -> str:
    return "\n".join([
        rows["header"],
        f"Allergies: {rows['allergies']}",
        f"Date: {rows['date']}",
        f"Rx {rows['drug']}",
        f"Sig: {rows['sig']}",
        f"Disp: {rows['disp']}",
        f"Refills: {rows['refills']}",
    ])


def read_image(image, model: GlyphNet | None = None) -> Reading:
    """Read every value row of a form image (PIL image, path or bytes) and parse the fields."""
    model = model or default_model()
    ink, angle = normalized_ink(image)
    rows, raw, rereads, first_date = {}, {}, [], None
    for row in ROWS:
        strip, scale = row_strip(ink, row)
        probs = model.predict_proba(windows(strip))
        adv = char_advances(model.classes, row, scale)
        text, conf, peaks = decode(probs, model.classes, model.none_index, adv)
        rows[row.name] = {"text": text, "confidence": conf}
        raw[row.name] = (probs, adv, peaks)
    texts = {k: v["text"] for k, v in rows.items()}
    if CLEAN_DATES:
        texts["date"] = clean_date(texts["date"])
    if REREAD_DATES:
        from app.ml.rx.rules import REFERENCE_DATE

        probs, adv, peaks = raw["date"]
        iso, date_conf, layout, digit_cols = _reread_date(peaks, probs, model.classes, adv, REFERENCE_DATE,
                                                          read=texts["date"])
        second = year_model() if YEAR_SECOND_OPINION and iso is not None else None
        if second is not None:
            strip, _ = row_strip(ink, ROW_BY_NAME["date"])
            alt = year_second_opinion(iso, layout, digit_cols, second.predict_proba(windows(strip)), second.classes,
                                      REFERENCE_DATE)
            if alt is not None:
                iso, date_conf = alt[0], min(date_conf, alt[1])
        if iso is not None:
            if iso != texts["date"]:
                rereads.append("date")
                first_date = texts["date"]
            # the re-read replaces the peak read, so its digits are what the row's confidence covers
            texts["date"] = iso
            rows["date"]["confidence"] = date_conf
    if CLEAN_DOSE:
        probs, adv, peaks = raw["sig"]
        sig_text, dose_conf = clean_dose(peaks, probs, model.classes, adv)
        if sig_text is not None:
            texts["sig"] = sig_text
            rows["sig"]["confidence"] = min(rows["sig"]["confidence"], dose_conf)
            rereads.append("dose")
    if CLEAN_SIG:
        texts["sig"] = clean_sig(texts["sig"])
    if CLEAN_ALLERGIES:
        texts["allergies"] = clean_allergies(texts["allergies"])
    fields = parse_fields(compose(texts))
    if CHECK_DOSE:
        from app.data.prescriptions.spec import TIMES_PER_DAY

        probs, adv, peaks = raw["sig"]
        sig_text, dose_conf = check_dose(peaks, probs, model.classes, adv, fields.get("quantity"),
                                         TIMES_PER_DAY.get(fields.get("frequency") or ""))
        if sig_text is not None:
            texts["sig"] = clean_sig(sig_text) if CLEAN_SIG else sig_text
            rows["sig"]["confidence"] = min(rows["sig"]["confidence"], dose_conf)
            fields = parse_fields(compose(texts))
            if "dose" not in rereads:
                rereads.append("dose")
    if CLEAN_STRENGTH:
        from app.ml.rx.rules import TABLET_STRENGTHS_MG

        probs, adv, peaks = raw["drug"]
        drug_text, strength_conf = clean_strength(peaks, probs, model.classes, adv, fields.get("drug_name"))
        if drug_text is not None:
            if _strength_digits(peaks) not in [str(v) for v in TABLET_STRENGTHS_MG.get(fields.get("drug_name"), ())]:
                rereads.append("strength")   # off the catalogue as read, so the strength came from the re-read
            texts["drug"] = drug_text
            # the row's confidence covers the digits the strength was finally read from
            rows["drug"]["confidence"] = min(rows["drug"]["confidence"], strength_conf)
            fields = parse_fields(compose(texts))
    if fields.get("date") is None:
        rows["date"]["confidence"] = 0.0   # no date could be read: nothing on that row is worth any confidence
    composed = compose(texts)
    field_conf = {f: rows[r]["confidence"] for f, r in FIELD_ROWS.items()}
    return Reading(rows=rows, text=composed, fields=fields, field_confidence=field_conf, angle=angle,
                   rereads=tuple(rereads), first_date=first_date)
