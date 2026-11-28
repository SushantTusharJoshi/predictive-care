"""OCR and field extraction for synthetic prescription images: preprocess, Tesseract, then parse the text.

extract_fields(image) = parse_fields(ocr_text(image)). Preprocessing and OCR need Pillow, numpy, pytesseract and
the tesseract binary; parse_fields is pure Python, so it can be tested and re-run on cached OCR text.
"""
import difflib
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from app.data.prescriptions.spec import PRESCRIBERS, load_catalogue

FIELDS = ("drug_name", "strength", "dose", "route", "frequency", "quantity", "refills", "prescriber", "date",
          "allergies")
TESSERACT_CONFIG = "--psm 4"
PREPROCESS_VERSION = "1"

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
# Characters Tesseract commonly confuses with digits inside a number
DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "l": "1", "I": "1", "i": "1", "|": "1",
                           "!": "1", "]": "1", "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2", "g": "9"})


def tesseract_available() -> bool:
    try:
        import pytesseract

        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- preprocessing (Pillow + numpy)

def preprocess(image, scale: float = 1.0, median: bool = True):
    """Grayscale, deskew and Otsu threshold; returns a binary (mode "L") PIL image.

    The grayscale is the red channel: the red banner, watermark and clinic stamp turn near-white there, while
    black print and blue handwriting stay dark.
    """
    import numpy as np
    from PIL import Image, ImageFilter

    img = _load(image).convert("RGB")
    gray = img.getchannel("R")
    if median:
        gray = gray.filter(ImageFilter.MedianFilter(3))
    angle = estimate_skew(np.asarray(gray))
    if angle:
        gray = gray.rotate(-angle, resample=Image.BICUBIC, fillcolor=255, expand=False)
    if scale != 1.0:
        gray = gray.resize((round(gray.width * scale), round(gray.height * scale)), Image.LANCZOS)
    arr = np.asarray(gray)
    t = otsu_threshold(arr)
    return Image.fromarray(np.where(arr > t, 255, 0).astype(np.uint8), "L")


def otsu_threshold(arr) -> int:
    import numpy as np

    hist = np.bincount(arr.ravel(), minlength=256).astype(float)
    total = hist.sum()
    w0 = np.cumsum(hist)
    mu = np.cumsum(hist * np.arange(256))
    w1 = total - w0
    with np.errstate(divide="ignore", invalid="ignore"):
        between = (mu[-1] * w0 / total - mu) ** 2 / (w0 * w1)
    return int(np.nanargmax(between))


def estimate_skew(arr, max_deg: float = 4.0, step: float = 0.25) -> float:
    """The rotation (degrees, PIL's counter-clockwise sign) that best aligns the text rows.

    Projection profile: rotate a downscaled ink mask by each candidate angle and keep the one whose row sums vary
    most (text lines turn into sharp peaks when level).
    """
    import numpy as np
    from PIL import Image

    small = Image.fromarray(arr).resize((arr.shape[1] // 2, arr.shape[0] // 2))
    ink = Image.fromarray(((np.asarray(small) < otsu_threshold(np.asarray(small))) * 255).astype(np.uint8))
    best, best_score = 0.0, -1.0
    for k in range(int(-max_deg / step), int(max_deg / step) + 1):
        deg = k * step
        rows = np.asarray(ink.rotate(-deg, resample=Image.NEAREST), dtype=float).sum(axis=1)
        score = float(np.var(np.diff(rows)))
        if score > best_score:
            best, best_score = deg, score
    return best


def ocr_text(image, config: str = TESSERACT_CONFIG) -> str:
    """Tesseract text of the preprocessed image."""
    import pytesseract

    return pytesseract.image_to_string(preprocess(image), lang="eng", config=config)


def extract_fields(image) -> dict:
    """Extract prescription fields from an image (PIL image, or a path to one).

    Returns a dict with FIELDS as keys, in the label format of app/data/prescriptions: drug_name (catalogue
    name), strength ("20 mg"), dose ("2 tablets"), route ("oral"), frequency ("once_daily" / "twice_daily"),
    quantity (int), refills (int), prescriber, date (ISO), allergies (raw text). A field that cannot be read is
    None.
    """
    return parse_fields(ocr_text(image))


def _load(image):
    from PIL import Image

    if isinstance(image, (str, Path)):
        with Image.open(image) as im:
            return im.copy()
    return image


# ---------------------------------------------------------------- parsing (pure Python)

@lru_cache(maxsize=1)
def medication_catalogue() -> tuple[str, ...]:
    """The app's medication names (MED_NAMES in app/data/ingest_synthea.py)."""
    return tuple(load_catalogue()["MED_NAMES"])


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _best_drug(line: str) -> tuple[str | None, float]:
    best, best_score = None, 0.0
    for word in re.findall(r"[A-Za-z]{4,}", line):
        for drug in medication_catalogue():
            score = _ratio(word, drug)
            if score > best_score:
                best, best_score = drug, score
    return best, best_score


def match_drug(lines: list[str], rx_line: int | None, cutoff: float = 0.75,
               rx_cutoff: float = 0.5) -> tuple[str | None, int | None]:
    """Fuzzy match against the catalogue: (drug, line index).

    On the Rx line a looser cutoff applies, since handwriting there is the drug name; elsewhere a word must be close.
    """
    if rx_line is not None:
        drug, score = _best_drug(lines[rx_line])
        if score >= rx_cutoff:
            return drug, rx_line
    best, best_score, best_line = None, cutoff, None
    for i, line in enumerate(lines):
        drug, score = _best_drug(line)
        if score > best_score:
            best, best_score, best_line = drug, score, i
    return best, best_line


def _num(token: str) -> int | None:
    fixed = token.strip(".,:;'\"").translate(DIGIT_FIX)
    return int(fixed) if fixed.isdigit() else None


def _find_line(lines: list[str], keyword: str, cutoff: float = 0.7) -> int | None:
    """Index of the line whose first word fuzzily matches keyword ('Disp', 'Refills', 'Sig', ...)."""
    best, best_score = None, cutoff
    for i, line in enumerate(lines):
        for word in re.findall(r"[A-Za-z]+", line)[:2]:
            score = _ratio(word, keyword)
            if score > best_score:
                best, best_score = i, score
    return best


def _dates(text: str) -> list[tuple[int, date]]:
    cleaned = text.replace("\u2014", "-").replace("\u2013", "-")
    pats = [
        (r"\b(\d{4})\s*[-.°]\s*(\d{1,2})\s*[-.°]\s*(\d{1,2})\b", "ymd"),
        (r"\b(\d{1,2})\s*[/.]\s*(\d{1,2})\s*[/.]\s*(\d{4})\b", "mdy"),
        (r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2})\s*[,.]?\s*(\d{4})\b", "bdy"),
    ]
    found = []
    for pat, kind in pats:
        for m in re.finditer(pat, cleaned):
            try:
                if kind == "ymd":
                    d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                elif kind == "mdy":
                    d = date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
                else:
                    month = MONTHS.get(m.group(1).lower())
                    if month is None:
                        continue
                    d = date(int(m.group(3)), month, int(m.group(2)))
            except ValueError:
                continue
            found.append((m.start(), d))
    return sorted(found)


def parse_date(text: str) -> str | None:
    """The first date in any of the generator's formats, as ISO; digits misread as letters are retried."""
    found = _dates(text)
    if not found:
        # retry with letter-for-digit fixes inside tokens that already hold a digit (a month name has none)
        fixed = re.sub(r"\S*\d\S*", lambda m: m.group(0).translate(DIGIT_FIX), text)
        found = _dates(fixed)
    return found[0][1].isoformat() if found else None


def parse_frequency(text: str) -> str | None:
    t = text.lower()
    if re.search(r"\btw\w*ce\b|\bb[i1l]d\b|\bt?wo\s+t\w*s\b", t):
        return "twice_daily"
    if re.search(r"\bon\w?ce\b|\bd\w?a\w?[il1]?ly\b|\ba\s+d\w?y\b", t):
        return "once_daily"
    return None


def parse_route(text: str) -> str | None:
    t = text.lower()
    return "oral" if re.search(r"\bby\s+m\w*h\b|\bo\w?ral\w*\b|\bp[o0]\b|\bp\.o\.", t) else None


def parse_fields(text: str) -> dict:
    """Fields from OCR text (see extract_fields for the format)."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    body = "\n".join(lines)
    fields: dict = dict.fromkeys(FIELDS)

    sig = _find_line(lines, "Sig")
    if sig is None:
        sig = _find_line(lines, "Take")
    rx_line = next((i for i, ln in enumerate(lines) if re.match(r"R[xX]\b", ln)), None)
    if rx_line is None and sig is not None and sig > 0:
        rx_line = sig - 1

    drug, drug_line = match_drug(lines, rx_line)
    fields["drug_name"] = drug
    if drug_line is not None:
        m = re.search(r"(\d[\dOolI]*)\s*m\s*[gq9o]\b", lines[drug_line])
        if m and _num(m.group(1)):
            fields["strength"] = f"{_num(m.group(1))} mg"

    if sig is not None:
        sig_text = " ".join(lines[sig:sig + 2]) if len(lines[sig]) < 25 else lines[sig]
        m = re.search(r"\bT\w{2,3}\s+(\S+)\s+\S*t?a?b", sig_text, flags=re.I) or \
            re.search(r"\bTak\w*\s+(\S+)", sig_text, flags=re.I)
        if m:
            n = _num(m.group(1)) or NUMBER_WORDS.get(m.group(1).lower())
            if n and n <= 12:
                fields["dose"] = f"{n} tablet" + ("s" if n > 1 else "")
        fields["frequency"] = parse_frequency(sig_text)
        fields["route"] = parse_route(sig_text)
    if fields["frequency"] is None:
        fields["frequency"] = parse_frequency(body)
    if fields["route"] is None:
        fields["route"] = parse_route(body)

    disp = _find_line(lines, "Disp")
    if disp is None or disp == sig:
        # the first line after the Sig line that counts tablets
        start = (sig + 1) if sig is not None else 0
        disp = next((i for i in range(start, len(lines)) if re.search(r"\d\s*t\w*b", lines[i])), None)
    if disp is not None:
        # a crossed-out first attempt comes before the corrected one, so keep the last count on the line
        nums = [_num(t) for t in re.findall(r"(\S*?\d\S*?)\s*t\w*b\w*", lines[disp])]
        nums = [n for n in nums if n]
        if nums:
            fields["quantity"] = nums[-1]

    ref = _find_line(lines, "Refills")
    if ref is None and disp is not None and disp + 1 < len(lines):
        ref = disp + 1
    if ref is not None:
        m = re.search(r"^\S+\s+(\S+)\s*$", lines[ref]) or re.search(r"[:;.]\s*(\S+)", lines[ref])
        if m:
            fields["refills"] = _num(m.group(1))

    date_line = _find_line(lines, "Date")
    fields["date"] = (parse_date(lines[date_line]) if date_line is not None else None) or parse_date(body)

    al = _find_line(lines, "Allergies")
    if al is not None:
        fields["allergies"] = re.sub(r"^\W*\w+\s*[:;.]?\s*[=\u2014-]?\s*", "", lines[al]).strip() or None

    fields["prescriber"] = match_prescriber(lines)
    return fields


def match_prescriber(lines: list[str]) -> str | None:
    """The fictional prescriber whose name best matches the start of a header line."""
    best, best_score = None, 0.75
    for line in lines[:8]:
        for name, _ in PRESCRIBERS:
            score = _ratio(line[:len(name)], name)
            if score > best_score:
                best, best_score = name, score
    return best
