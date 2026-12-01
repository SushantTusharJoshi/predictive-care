"""Five more fictional prescription layouts, pen-style handwriting and photo-style captures (Pillow and numpy).

The labels start from spec.build_labels (same catalogue, plausibility table, class plan and chunk seeds), so a chunk
of 30 keeps 16 valid, 8 needs_clarification, 3 unsafe_dose and 3 expired forms. Two of the needs_clarification
problems change: one missing strength becomes a date after the reference date ("future_date") and one illegible
dose becomes an illegible drug name ("illegible_drug"). Each label then gets a layout, a paper tint, a date format
(MM/DD/YYYY, M/D/YY or DD-Mon-YYYY), a handwriting style, zero to two extra drug lines and a capture.

Layouts (all fictional, 555 phone numbers, the red SYNTHETIC banner on every sheet):
    own2       our clinic's header, Date top right, numbered Rx lines, Sig, Disp, Refills
    pad        classic pad: Rx logo, Pt / DOB / All on the left, Date / Ht / Wt on the right, Rx, Sig, Disp, Ref,
               F/U and checkboxes, pink paper
    table      boxed grid: one label cell and one value cell per row, pale blue paper
    tearoff    narrow tear-off pad (portrait), Name / Date / Allergies / Rx / Sig / Qty / Refills, yellow paper
    discharge  discharge sheet: patient block, then a medication table with column headers (values below them)

Extra drug lines are always within the plausibility table and never conflict with the allergies, so the class is
the first drug's, as in spec.py. The reader is scored on the first drug only.

Handwriting styles: "printed", "jitter" (render.py's glyph jitter) and "pen" (each glyph thinned to a one-pixel
skeleton, warped, slanted and drawn with a 1 to 3 pixel pen, sometimes joined to the next one like cursive), and
"font": a real handwriting font from fonts/ (render.font_text, per-glyph jitter scaled by the label's "jitter").
build_font_labels gives the training-font set: the same labels as build_layout_labels, every value in one of the
12 TRAIN fonts of fonts/split.json (never a TEST font), with an ink, a jitter level and one of five captures.

render_layout(label) returns (image, glyphs): glyphs are (x, y, char) centres of every character drawn in dark ink
(printed labels and handwritten values alike, "~" for scribbles), in the image's pixels. The traces are what
train_reader uses to label its windows. capture(image, label) applies the photo effects; with "perspective" the
sheet is warped onto a background, as a phone photo of a sheet on a table.
"""
from __future__ import annotations

import io
import math
import random
from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from app.data.prescriptions.spec import (
    CLINIC,
    PLAUSIBILITY,
    REFERENCE_DATE,
    TIMES_PER_DAY,
    build_labels,
)

if TYPE_CHECKING:
    from app.data.prescriptions.render import FontHand

LAYOUTS = ("own2", "pad", "table", "tearoff", "discharge")
CAPTURES = ("flat", "photo", "perspective")     # train on flat and photo; test on all three
DATE_FORMATS = ("MM/DD/YYYY", "M/D/YY", "DD-Mon-YYYY")
HANDS = ("printed", "jitter", "pen", "pen")
PAPER = {"own2": (250, 248, 240), "pad": (250, 228, 232), "table": (234, 241, 250), "tearoff": (252, 246, 210),
         "discharge": (236, 246, 236)}
SIZE = {"tearoff": (900, 1200)}
INK_PRINT = (25, 25, 30)
INK_PENS = ((20, 40, 140), (30, 30, 38), (25, 60, 150))
RED = (190, 30, 30)
MARK = "SYNTHETIC - NOT A VALID PRESCRIPTION"
CLINICS = {"own2": CLINIC,
           "pad": ("Brookline Sample Family Clinic", "12 Example Ave, Testville", "(555) 014-0142"),
           "table": ("Harbor Test Medical Group", "400 Mock Road, Sampletown", "(555) 016-0160"),
           "tearoff": ("Cedar Fictive Health", "9 Placeholder Lane", "(555) 017-0177"),
           "discharge": ("Lakeside Synthetic Hospital", "1 Demo Drive, Testville", "(555) 018-0188")}
SIG_ROUTES = ("by mouth", "orally", "PO")
# Inks for the font hands: colour, stroke width, opacity (render.FontHand)
INKS = {"blue ballpoint": ((20, 40, 140), 0, 1.0), "blue gel pen": ((25, 55, 165), 1, 1.0),
        "pencil": ((85, 85, 92), 0, 0.8), "black felt pen": ((22, 22, 28), 1, 1.0),
        "black ballpoint": ((30, 30, 38), 0, 1.0)}
FONT_CAPTURES = ("flat", "photo", "perspective", "crumpled", "lowlight")
FONT_DIR = Path(__file__).with_name("fonts")    # the same folder as render.FONT_DIR (render imports Pillow)
JITTER_LEVELS = (0.5, 1.0, 1.8, 3.0)            # render.JITTER's values: clear, average, messy, illegible scrawl


def font_split() -> dict:
    import json

    return json.loads((FONT_DIR / "split.json").read_text())


SIG_FREQS = {"once_daily": ("once daily", "daily", "once a day"), "twice_daily": ("twice daily", "BID",
                                                                                  "two times a day")}


# ---------------------------------------------------------------- labels

def format_date(iso: str, fmt: str) -> str:
    from datetime import date

    d = date.fromisoformat(iso)
    if fmt == "MM/DD/YYYY":
        return d.strftime("%m/%d/%Y")
    if fmt == "M/D/YY":
        return f"{d.month}/{d.day}/{d.year % 100:02d}"
    return d.strftime("%d-%b-%Y")


def _extra_drugs(lab: dict, rng: random.Random, n: int) -> list[dict]:
    from app.ml.rx.rules import allergy_conflict

    out = []
    pool = [d for d in sorted(PLAUSIBILITY)
            if d != lab["true_values"]["drug_name"] and not allergy_conflict(d, lab["allergies"])]
    for drug in rng.sample(pool, n):
        strengths, max_daily = PLAUSIBILITY[drug]
        strength = rng.choice(strengths)
        freq = rng.choice([f for f in TIMES_PER_DAY if strength * TIMES_PER_DAY[f] <= max_daily] or ["once_daily"])
        out.append({"drug_name": drug, "strength": f"{strength} mg", "dose": "1 tablet", "frequency": freq})
    return out


def build_layout_labels(seed: int, count: int = 30) -> list[dict]:
    """spec.build_labels(seed, count) with two problems changed (see the module doc) and the layout options."""
    labels = build_labels(seed=seed, count=count)
    rng = random.Random(f"layouts-{seed}")
    changed = {"missing_strength": "future_date", "illegible_dose": "illegible_drug"}
    for lab in labels:
        new = changed.pop(lab["problem"], None) if lab["problem"] in changed else None
        if new == "future_date":
            lab["problem"] = new
            lab["fields"]["strength"] = lab["true_values"]["strength"]
            future = REFERENCE_DATE + timedelta(days=rng.randint(30, 800))
            lab["fields"]["date"] = lab["true_values"]["date"] = future.isoformat()
        elif new == "illegible_drug":
            lab["problem"] = new
            lab["fields"]["dose"] = lab["true_values"]["dose"]
            lab["fields"]["drug_name"] = None
        layout = rng.choice(LAYOUTS)
        lab["layout"] = {
            "layout": layout,
            "date_format": rng.choice(DATE_FORMATS),
            "hand": rng.choice(HANDS),
            "pen": list(rng.choice(INK_PENS)),
            "extra_drugs": _extra_drugs(lab, rng, rng.choice([0, 0, 1, 1, 2])),
            "capture": rng.choice(CAPTURES),
            "rotation_deg": round(rng.uniform(-2.5, 2.5), 2) if rng.random() < 0.5 else 0.0,
            "tint": [rng.randint(-6, 4) for _ in range(3)],
        }
    return labels


def build_font_labels(seed: int, count: int = 30) -> list[dict]:
    """build_layout_labels(seed, count) with every value written in a TRAIN handwriting font: a font, a jitter
    level (render.JITTER), an ink (INKS) and a capture (FONT_CAPTURES) per label, and on 15% of them the field
    labels handwritten too (hand_labels). The class plan is unchanged."""
    labels = build_layout_labels(seed, count)
    fonts = font_split()["train"]
    rng = random.Random(f"fonts-{seed}")
    for lab in labels:
        ink = rng.choice(sorted(INKS))
        lab["layout"].update({"hand": "font", "font": rng.choice(fonts), "jitter": rng.choice(JITTER_LEVELS),
                              "ink": ink, "pen": list(INKS[ink][0]), "capture": rng.choice(FONT_CAPTURES),
                              "hand_labels": rng.random() < 0.15})
    return labels


# ---------------------------------------------------------------- pen-style glyphs

def _font(size: int):
    from PIL import ImageFont

    return ImageFont.load_default(size=size)


def thin(mask):
    """Zhang-Suen thinning of a bool array to one-pixel-wide strokes (numpy)."""
    import numpy as np

    b = mask.astype(np.uint8).copy()
    while True:
        changed = False
        for step in (0, 1):
            p = np.pad(b, 1)
            n = [p[:-2, 1:-1], p[:-2, 2:], p[1:-1, 2:], p[2:, 2:], p[2:, 1:-1], p[2:, :-2], p[1:-1, :-2], p[:-2, :-2]]
            total = sum(x.astype(np.int16) for x in n)
            seq = n + [n[0]]
            trans = sum(((seq[i] == 0) & (seq[i + 1] == 1)).astype(np.int16) for i in range(8))
            p2, p4, p6, p8 = n[0], n[2], n[4], n[6]
            cond = ((p2 * p4 * p6 == 0) & (p4 * p6 * p8 == 0)) if step == 0 else \
                ((p2 * p4 * p8 == 0) & (p2 * p6 * p8 == 0))
            kill = (b == 1) & (total >= 2) & (total <= 6) & (trans == 1) & cond
            if kill.any():
                b[kill] = 0
                changed = True
        if not changed:
            return b.astype(bool)


@lru_cache(maxsize=2048)
def _skeleton(ch: str, size: int):
    """The glyph drawn at twice `size`, thinned: a bool array and its left offset (for the advance)."""
    import numpy as np
    from PIL import Image, ImageDraw

    font = _font(size * 2)
    w = int(font.getlength(ch)) + 16
    tile = Image.new("L", (w, size * 3), 0)
    ImageDraw.Draw(tile).text((8, 4), ch, font=font, fill=255)
    return thin(np.asarray(tile) > 110)


def _pen_tile(ch: str, size: int, rng: random.Random, slant: float, width: int):
    """An L tile of one pen-style glyph at `size` (the skeleton warped by a random mesh, sheared, then stroked)."""
    import numpy as np
    from PIL import Image, ImageFilter

    sk = Image.fromarray((_skeleton(ch, size) * 255).astype(np.uint8))
    w, h = sk.size
    j = 0.06 * size * 2
    # a 2 x 2 mesh with jittered corners bends the strokes smoothly
    mesh = []
    for gx in range(2):
        for gy in range(2):
            x0, y0, x1, y1 = gx * w // 2, gy * h // 2, (gx + 1) * w // 2, (gy + 1) * h // 2
            quad = []
            for (qx, qy) in ((x0, y0), (x0, y1), (x1, y1), (x1, y0)):
                inner = 0 < qx < w and 0 < qy < h
                quad += [qx + (rng.uniform(-j, j) if inner else 0), qy + (rng.uniform(-j, j) if inner else 0)]
            mesh.append(((x0, y0, x1, y1), tuple(quad)))
    sk = sk.transform(sk.size, Image.MESH, mesh, Image.BILINEAR)
    shear = math.tan(math.radians(slant + rng.uniform(-6, 6)))
    sk = sk.transform(sk.size, Image.AFFINE, (1, shear, -shear * h / 2, 0, 1, 0), Image.BILINEAR)
    sk = sk.resize((max(1, w // 2), max(1, h // 2)), Image.BILINEAR).point(lambda v: 255 if v > 40 else 0)
    if width > 1:
        sk = sk.filter(ImageFilter.MaxFilter(3))
    return sk.filter(ImageFilter.GaussianBlur(0.4 if width < 3 else 0.7))


# ---------------------------------------------------------------- drawing with traces

class Sheet:
    """A canvas that records the centre of every dark-ink character it draws."""

    def __init__(self, size, paper, rng: random.Random, hand: str, pen, font: FontHand | None = None,
                 hand_labels: bool = False):
        from PIL import Image, ImageDraw

        self.img = Image.new("RGB", size, paper)
        self.draw = ImageDraw.Draw(self.img)
        self.rng, self.hand, self.pen = rng, hand, tuple(pen)
        self.glyphs: list[tuple[float, float, str]] = []
        # one writer per sheet: pen width, slant and letter spacing stay the same on every value
        self.pen_width, self.slant, self.squeeze = rng.choice([1, 2, 2, 3]), rng.uniform(-14, 4), rng.uniform(0.78, 0.95)
        # hand "font": the handwriting font; hand_labels: field labels written by hand too (no printed labels)
        self.font, self.hand_labels = font, hand_labels

    def _join(self, x, y, size, end=None, trace=True):
        """Record a space between the previous text and text starting at (x, y) when they share a line; then
        remember where this text ends."""
        last = getattr(self, "_last", None)
        if trace and last is not None and abs(y - last[1]) <= 10 and 0 < x - last[0] < 70:
            self.glyphs.append(((x + last[0]) / 2, y + 0.6 * size, " "))
        if end is not None:
            self._last = (end, y)

    def printed(self, xy, text: str, size: int, fill=INK_PRINT, trace: bool = True, bold: bool = False) -> int:
        x, y = xy
        font = _font(size)
        self.draw.text((x, y), text, font=font, fill=fill, stroke_width=1 if bold else 0, stroke_fill=fill)
        self._join(x, y, size, trace=trace)
        if trace:
            for i, ch in enumerate(text):
                self.glyphs.append((x + font.getlength(text[:i]) + font.getlength(ch) / 2, y + 0.6 * size, ch))
        end = x + int(font.getlength(text))
        self._last = (end, y) if trace else None
        return end

    def value(self, xy, text: str, size: int) -> int:
        """Write a handwritten (or printed) value in this sheet's style; return the x where it ends."""
        if self.hand == "printed":
            return self.printed(xy, text, size, fill=self.pen if self.rng.random() < 0.5 else INK_PRINT)
        self._join(xy[0], xy[1], size)
        if self.hand == "font":
            from app.data.prescriptions.render import font_text

            end, glyphs = font_text(self.img, xy, text, size, self.rng, self.font)
            self.glyphs += glyphs
        else:
            end = self._jitter(xy, text, size) if self.hand == "jitter" else self._pen(xy, text, size)
        self._last = (end, xy[1])
        return end

    def _jitter(self, xy, text, size) -> int:
        from PIL import Image, ImageDraw

        x, y = xy
        rng = self.rng
        slant = rng.uniform(-6, 2)
        for ch in text:
            s = max(10, int(size * rng.uniform(0.88, 1.12)))
            font = _font(s)
            if ch == " ":
                adv = int(font.getlength(" ") * rng.uniform(0.9, 1.4))
                self.glyphs.append((x + adv / 2, y + 0.6 * size, " "))
                x += adv
                continue
            w = int(font.getlength(ch)) + 8
            tile = Image.new("L", (w + 8, s + 16), 0)
            ImageDraw.Draw(tile).text((4, 4), ch, font=font, fill=255, stroke_width=rng.choice([0, 1]),
                                      stroke_fill=255)
            tile = tile.rotate(slant + rng.uniform(-7, 7), resample=Image.BICUBIC, expand=True)
            ty = y + rng.randint(-3, 3) + (size - s)
            self.img.paste(self.pen, (x, ty), tile)
            box = tile.getbbox()
            if box:
                self.glyphs.append((x + (box[0] + box[2]) / 2, ty + (box[1] + box[3]) / 2, ch))
            x += int(font.getlength(ch) * rng.uniform(0.86, 1.0))
        return x

    def _pen(self, xy, text, size) -> int:
        x, y = xy
        rng = self.rng
        slant, width, squeeze = self.slant, self.pen_width, self.squeeze
        prev_end = None
        for ch in text:
            s = max(10, int(size * rng.uniform(0.9, 1.1)))
            font = _font(s)
            if ch == " ":
                adv = int(font.getlength(" ") * rng.uniform(0.8, 1.5))
                self.glyphs.append((x + adv / 2, y + 0.6 * size, " "))
                x += adv
                prev_end = None
                continue
            tile = _pen_tile(ch, s, rng, slant, width)
            ty = y + rng.randint(-3, 3) + (size - s) + 2
            self.img.paste(self.pen, (x - 4, ty), tile)
            box = tile.getbbox()
            if box:
                self.glyphs.append((x - 4 + (box[0] + box[2]) / 2, ty + (box[1] + box[3]) / 2, ch))
                left = (x - 4 + box[0], ty + box[3] - 2)
                if prev_end is not None and ch.isalpha() and rng.random() < 0.5:   # a cursive join
                    self.draw.line([prev_end, left], fill=self.pen, width=max(1, width - 1))
                prev_end = (x - 4 + box[2], ty + box[3] - 2) if ch.isalpha() else None
            x += int(font.getlength(ch) * squeeze)
        return x

    def scribble(self, x, y, width, height, trace=True) -> int:
        rng = self.rng
        pts = []
        steps = max(8, width // 6)
        for k in range(steps + 1):
            pts.append((x + width * k / steps, y + height / 2 + rng.uniform(-height / 2, height / 2) * (1 if k % 2 else -0.6)))
        self.draw.line(pts, fill=self.pen, width=rng.choice([2, 3]), joint="curve")
        if trace:
            self._join(x, y - height // 4, 30)
            n = max(1, width // 30)
            self.glyphs += [(x + width * (k + 0.5) / n, y + height / 2, "~") for k in range(n)]
            self._last = (x + width, y - height // 4)
        return x + width

    def label(self, xy, text, size) -> int:
        if self.hand_labels:
            return self.value(xy, text, size + 4)
        return self.printed(xy, text, size, bold=self.rng.random() < 0.3)

    def field(self, label_xy, label, value, label_size, value_size, gap=None) -> int:
        end = self.label(label_xy, label, label_size)
        g = gap if gap is not None else self.rng.randint(18, 44)
        if value is None:
            return end
        return self.value((end + g, label_xy[1] - (value_size - label_size) // 2 - 2), value, value_size)

    def banner(self, width):
        self.draw.rectangle((0, 0, width, 46), fill=RED)
        self.draw.text((width // 2, 23), MARK, font=_font(26), fill=(255, 255, 255), anchor="mm")

    def rule(self, y, x0, x1, width=2, fill=INK_PRINT):
        self.draw.line((x0, y, x1, y), fill=fill, width=width)


def _sig(lab: dict, rng: random.Random) -> tuple[str, str | None, str]:
    t = lab["true_values"]
    return "Take", (None if lab["fields"]["dose"] is None else t["dose"]), \
        f"{rng.choice(SIG_ROUTES)} {rng.choice(SIG_FREQS[t['frequency']])}"


def _drug_line(sheet: Sheet, xy, lab: dict, size: int, prefix: str = "") -> int:
    """The first drug: name (or a scrawl when illegible), strength (or a blank) and 'tablet'."""
    t, f = lab["true_values"], lab["fields"]
    x, y = xy
    if prefix:
        x = sheet.value((x, y), prefix, size) + 10
    if f["drug_name"] is None:
        x = sheet.scribble(x, y + size // 4, 30 * max(3, len(t["drug_name"]) // 2), size // 2 + 4) + 16
    else:
        x = sheet.value((x, y), t["drug_name"].capitalize(), size) + 16
    if f["strength"] is not None:
        x = sheet.value((x, y), f["strength"], size) + 16
    return sheet.value((x, y), "tablet", size)


def _extra_lines(sheet: Sheet, x, y, step, lab, size, numbered: bool) -> int:
    rng = sheet.rng
    for i, d in enumerate(lab["layout"]["extra_drugs"]):
        yy = y + step * (i + 1)
        xx = sheet.value((x, yy), f"{i + 2})", size) + 10 if numbered else x
        freq = "BID" if d["frequency"] == "twice_daily" else rng.choice(["daily", "QD"])
        sheet.value((xx, yy), f"{d['drug_name'].capitalize()} {d['strength']} 1 tab PO {freq}", size)
    return y + step * (len(lab["layout"]["extra_drugs"]) + 1)


def _signature(sheet: Sheet, x, y, width=300):
    sheet.scribble(x, y, width, 40)


def render_layout(label: dict):
    """(RGB image, glyph centres) for one layout label; the randomness is seeded from the label's seed and id."""
    from PIL import Image

    lay = label["layout"]
    rng = random.Random(f"{label['seed']}-{label['id']}-layout")
    name = lay["layout"]
    size = SIZE.get(name, (1200, 900))
    paper = tuple(max(0, min(255, c + d)) for c, d in zip(lay.get("paper") or PAPER[name], lay["tint"], strict=True))
    font = None
    if lay["hand"] == "font":
        from app.data.prescriptions.render import FontHand

        color, stroke, alpha = INKS[lay["ink"]]
        font = FontHand(lay["font"], float(lay["jitter"]), color, stroke, alpha)
    sheet = Sheet(size, paper, rng, lay["hand"], lay["pen"], font, bool(lay.get("hand_labels")))
    {"own2": _own2, "pad": _pad, "table": _table, "tearoff": _tearoff, "discharge": _discharge}[name](sheet, label)
    img, glyphs = sheet.img, sheet.glyphs
    if lay["rotation_deg"]:
        deg = lay["rotation_deg"]
        img = img.rotate(deg, resample=Image.BICUBIC, fillcolor=paper)
        glyphs = [(*rotate_point(x, y, deg, img.width / 2, img.height / 2), ch) for x, y, ch in glyphs]
    return img, glyphs


def rotate_point(x, y, deg, cx, cy):
    """(x, y) after PIL's Image.rotate(deg) about (cx, cy) (counter-clockwise on screen, y pointing down)."""
    a = math.radians(deg)
    dx, dy = x - cx, y - cy
    return cx + dx * math.cos(a) + dy * math.sin(a), cy - dx * math.sin(a) + dy * math.cos(a)


def _date(label):
    return format_date(label["fields"]["date"], label["layout"]["date_format"])


def _own2(s: Sheet, lab: dict):
    r = s.rng
    w = s.img.width
    s.banner(w)
    clinic, address, phone = CLINIC
    s.printed((50, 62), clinic, 32)
    s.printed((50, 102), f"{address}   Tel {phone}", 18)
    s.printed((50, 128), f"{lab['fields']['prescriber']}   Synthetic prescriber ID {lab['prescriber_id']}", 18)
    s.field((780 + r.randint(-20, 20), 96 + r.randint(-6, 6)), "Date:", _date(lab), 22, r.randint(26, 32))
    s.rule(165, 50, w - 50)
    s.field((50, 185), "Patient:", lab["patient"], 22, 28)
    s.field((50, 230), "Allergies:", lab["allergies"], 22, 28)
    rx_red = r.random() < 0.5
    s.printed((50, 290), "Rx", 64, fill=RED if rx_red else INK_PRINT, trace=not rx_red)
    vs = r.randint(28, 34)
    _drug_line(s, (190, 300), lab, vs, prefix="1)")
    y = _extra_lines(s, 190, 300, 56, lab, vs, numbered=True)
    y = max(y + 10, 470)
    take, dose, rest = _sig(lab, r)
    x = s.label((50, y), "Sig:", 24) + r.randint(18, 40)
    x = s.value((x, y - 4), take, vs) + 12
    x = (s.scribble(x, y, 110, 26) if dose is None else s.value((x, y - 4), dose, vs)) + 12
    s.value((x, y - 4), rest, vs)
    s.field((50, y + 66), "Disp:", f"{lab['true_values']['quantity']} tablets", 24, vs)
    s.field((50, y + 126), "Refills:", str(lab["true_values"]["refills"]), 24, vs)
    _signature(s, 640, 760)
    s.rule(810, 600, 1000, 1)
    s.printed((600, 818), "Prescriber signature (synthetic)", 16)
    s.printed((50, 860), "Valid for 1 year from the date written. " + MARK + ".", 16, fill=RED, trace=False)


def _pad(s: Sheet, lab: dict):
    r = s.rng
    w = s.img.width
    s.banner(w)
    s.printed((40, 60), "Rx", 90, fill=RED, trace=False)
    clinic, address, phone = CLINICS["pad"]
    s.printed((300, 64), clinic, 30)
    s.printed((380, 100), "Primary Care", 22)
    s.printed((300, 132), f"{address} | Tel {phone}", 17)
    s.printed((960, 70), f"No. {r.randint(10000, 99999)}", 26, fill=RED, trace=False)
    s.rule(170, 30, w - 30)
    ls, vs = r.randint(20, 24), r.randint(26, 32)
    s.field((50, 195), "Pt.:", lab["patient"], ls, vs)
    s.field((50, 240), "DOB:", f"{r.randint(1, 12)}/{r.randint(1, 28)}/{r.randint(40, 99)}", ls, vs)
    s.field((50, 285), "All:", lab["allergies"], ls, vs)
    s.field((740 + r.randint(-20, 20), 205), "Date:", _date(lab), ls, vs)
    s.field((740, 250), "Ht", f"{r.randint(150, 190)} cm", ls - 2, vs - 4)
    s.field((740, 290), "Wt", f"{r.randint(50, 110)} kg", ls - 2, vs - 4)
    s.rule(335, 30, w - 30)
    x = s.printed((50, 360), "Rx", 36) + r.randint(30, 60)
    _drug_line(s, (x, 358), lab, vs)
    y = _extra_lines(s, x, 358, 48, lab, vs, numbered=False)
    y = max(y + 10, 470)
    take, dose, rest = _sig(lab, r)
    x = s.label((50, y), "Sig:", ls) + r.randint(18, 40)
    x = s.value((x, y - 4), take, vs) + 12
    x = (s.scribble(x, y, 110, 26) if dose is None else s.value((x, y - 4), dose, vs)) + 12
    s.value((x, y - 4), rest, vs)
    s.field((50, y + 70), "Disp:", f"{lab['true_values']['quantity']} tablets", ls, vs)
    s.field((50, y + 125), "Ref:", str(lab["true_values"]["refills"]), ls, vs)
    s.field((50, y + 180), "F/U:", f"{r.randint(2, 4)} wks", ls, vs)
    for k, text in enumerate(("DAW", "Generic OK", "NR", "RF x")):
        bx = 50 + k * 210
        s.draw.rectangle((bx, 838, bx + 18, 856), outline=INK_PRINT, width=2)
        s.printed((bx + 26, 836), text, 18)
    s.printed((760, 790), lab["fields"]["prescriber"], 18)
    _signature(s, 760, 720, 320)


def _table(s: Sheet, lab: dict):
    r = s.rng
    w = s.img.width
    s.banner(w)
    clinic, address, phone = CLINICS["table"]
    s.printed((50, 60), clinic, 30)
    s.printed((50, 98), f"{address}   Tel {phone}   Prescriber: {lab['fields']['prescriber']}", 17)
    rows = [("Patient", lab["patient"]), ("Allergies", lab["allergies"]), ("Date", _date(lab)), ("Medication", None),
            ("Directions", None), ("Quantity", f"{lab['true_values']['quantity']} tablets"),
            ("Refills", str(lab["true_values"]["refills"]))]
    top, h, split = 140, 92, 290 + r.randint(-20, 20)
    vs = r.randint(26, 32)
    line = (150, 150, 160)
    for i, (name, value) in enumerate(rows):
        y = top + i * h
        s.draw.rectangle((40, y, w - 40, y + h), outline=line, width=2)
        s.draw.line((split, y, split, y + h), fill=line, width=2)
        s.label((56, y + 30), name, 22)
        vx, vy = split + 20, y + 26
        if name == "Medication":
            _drug_line(s, (vx, vy), lab, vs)
            if lab["layout"]["extra_drugs"]:
                d = lab["layout"]["extra_drugs"][0]
                s.value((vx + 560, vy), f"+ {d['drug_name'].capitalize()} {d['strength']}", vs - 6)
        elif name == "Directions":
            take, dose, rest = _sig(lab, r)
            x = s.value((vx, vy), take, vs) + 12
            x = (s.scribble(x, vy + 4, 110, 26) if dose is None else s.value((x, vy), dose, vs)) + 12
            s.value((x, vy), rest, vs)
        else:
            s.value((vx, vy), value, vs)
    _signature(s, 820, 790, 260)


def _tearoff(s: Sheet, lab: dict):
    r = s.rng
    w = s.img.width
    for x in range(0, w, 24):
        s.draw.line((x, 6, x + 12, 6), fill=(120, 120, 120), width=2)
    s.draw.rectangle((0, 14, w, 56), fill=RED)
    s.draw.text((w // 2, 35), "SYNTHETIC - NOT VALID", font=_font(26), fill=(255, 255, 255), anchor="mm")
    clinic, address, phone = CLINICS["tearoff"]
    s.printed((40, 74), clinic, 28)
    s.printed((40, 110), f"{address}  {phone}", 16)
    s.printed((40, 134), lab["fields"]["prescriber"], 18)
    s.rule(168, 30, w - 30)
    ls, vs = r.randint(20, 24), r.randint(26, 30)
    s.field((40, 195), "Name:", lab["patient"], ls, vs)
    s.field((40, 255), "Date:", _date(lab), ls, vs)
    s.field((40, 315), "Allergies:", lab["allergies"], ls, vs)
    x = s.printed((40, 400), "Rx:", 30) + r.randint(20, 40)
    _drug_line(s, (x, 398), lab, vs)
    y = _extra_lines(s, x, 398, 54, lab, vs, numbered=False)
    y = max(y + 20, 560)
    take, dose, rest = _sig(lab, r)
    x = s.label((40, y), "Sig:", ls) + r.randint(16, 30)
    x = s.value((x, y - 4), take, vs) + 10
    x = (s.scribble(x, y, 100, 26) if dose is None else s.value((x, y - 4), dose, vs)) + 10
    s.value((40 + 70, y + 46), rest, vs)    # the sig wraps onto a second line on this narrow pad
    s.field((40, y + 120), "Qty:", f"{lab['true_values']['quantity']} tablets", ls, vs)
    s.field((40, y + 180), "Refills:", str(lab["true_values"]["refills"]), ls, vs)
    _signature(s, 420, 1000, 300)
    s.rule(1060, 400, 860, 1)
    s.printed((40, 1150), MARK, 16, fill=RED, trace=False)


def _discharge(s: Sheet, lab: dict):
    r = s.rng
    w = s.img.width
    s.banner(w)
    clinic, address, phone = CLINICS["discharge"]
    s.printed((50, 60), clinic, 30)
    s.printed((50, 98), f"Discharge medications   {address}   {phone}", 18)
    s.printed((50, 124), f"Discharging physician: {lab['fields']['prescriber']}", 18)
    s.rule(160, 40, w - 40)
    ls, vs = 22, r.randint(26, 30)
    s.field((50, 180), "Patient:", lab["patient"], ls, vs)
    s.field((640, 180), "DOB:", f"{r.randint(1, 28):02d}-Mar-19{r.randint(40, 99)}", ls, vs)
    s.field((50, 232), "Allergies:", lab["allergies"], ls, vs)
    s.field((640, 232), "Date:", _date(lab), ls, vs)
    cols = (("Medication", 50), ("Directions", 520), ("Qty", 900), ("Refills", 1040))
    s.draw.rectangle((40, 300, w - 40, 340), fill=(215, 225, 215))
    for name, x in cols:
        s.label((x + 6, 308), name, 22)
    take, dose, rest = _sig(lab, r)
    y = 360
    _drug_line(s, (60, y), lab, vs - 2)
    x = s.value((530, y), take, vs - 2) + 10
    x = (s.scribble(x, y + 4, 80, 24) if dose is None else s.value((x, y), dose, vs - 2)) + 10
    s.value((530, y + 44), rest, vs - 2)
    s.value((910, y), str(lab["true_values"]["quantity"]), vs - 2)
    s.value((1050, y), str(lab["true_values"]["refills"]), vs - 2)
    for i, d in enumerate(lab["layout"]["extra_drugs"]):
        yy = y + 110 + 70 * i
        s.value((60, yy), f"{d['drug_name'].capitalize()} {d['strength']}", vs - 2)
        s.value((530, yy), "1 tab PO " + ("BID" if d["frequency"] == "twice_daily" else "daily"), vs - 2)
    _signature(s, 760, 760, 300)
    s.printed((50, 860), MARK + ". For model evaluation only.", 16, fill=RED, trace=False)


# ---------------------------------------------------------------- photo-style capture

def capture(img, label: dict, kind: str | None = None):
    """The sheet as a photo: uneven light, fold shading, glare, blur, noise and JPEG or WebP compression; with
    kind "perspective" also warped onto a darker background, as a phone photo. "flat" is a clean scan.
    "crumpled" is a photo with 3 to 5 folds and finer crumple shading, "lowlight" a photo in dim light
    (0.45 to 0.7) with a soft shadow across one side and a glare spot; both draw from a second random stream, so
    the other kinds are exactly as before."""
    import numpy as np
    from PIL import Image, ImageFilter

    kind = kind or label["layout"]["capture"]
    rng = np.random.default_rng(abs(hash_seed(label)) % (2 ** 32))
    if kind == "flat":
        return img
    w, h = img.size
    arr = np.asarray(img, dtype=np.float32)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    # uneven light: a tilted plane times a vignette
    gx, gy = rng.uniform(-0.25, 0.25), rng.uniform(-0.25, 0.25)
    light = 1.0 + gx * (xx / w - 0.5) + gy * (yy / h - 0.5)
    light *= 1.0 - rng.uniform(0.0, 0.35) * (((xx / w - 0.5) ** 2 + (yy / h - 0.5) ** 2) / 0.5)
    # crumple: low-frequency shading noise and a few fold lines
    coarse = rng.normal(0, 1, size=(5, 7)).astype(np.float32)
    coarse = np.asarray(Image.fromarray(coarse).resize((w, h), Image.BICUBIC))
    light *= 1.0 + rng.uniform(0.02, 0.08) * coarse
    for _ in range(rng.integers(0, 4)):
        a = rng.uniform(0, math.pi)
        c = rng.uniform(0.2, 0.8)
        dist = (xx / w - c) * math.cos(a) + (yy / h - 0.5) * math.sin(a)
        light *= 1.0 - rng.uniform(0.05, 0.18) * np.exp(-(dist / rng.uniform(0.004, 0.02)) ** 2) * (dist > 0)
    light *= rng.uniform(0.7, 1.0)
    if kind in ("crumpled", "lowlight"):
        light = _harder_light(light, xx / w, yy / h, kind, np.random.default_rng(abs(hash_seed(label) + 1) % (2 ** 32)))
    arr = arr * light[..., None]
    if rng.random() < 0.4:   # glare
        cx, cy, rad = rng.uniform(0.2, 0.8) * w, rng.uniform(0.2, 0.8) * h, rng.uniform(0.05, 0.15) * w
        arr += rng.uniform(40, 110) * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * rad ** 2))[..., None]
    arr += rng.normal(0, rng.uniform(2, 8), size=(h, w, 1))
    out = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")
    if rng.random() < 0.5:
        out = out.filter(ImageFilter.GaussianBlur(rng.uniform(0.4, 1.2)))
    if kind == "perspective":
        out = _perspective(out, rng)
    buf = io.BytesIO()
    if rng.random() < 0.5:
        out.save(buf, format="JPEG", quality=int(rng.integers(35, 85)))
    else:
        out.save(buf, format="WEBP", quality=int(rng.integers(40, 85)))
    buf.seek(0)
    with Image.open(buf) as im:
        return im.convert("RGB")


def _harder_light(light, u, v, kind, rng):
    """Extra folds and crumple shading ("crumpled"), or dim light, a shadow and a glare spot ("lowlight"); u and v
    are the pixel positions over the image size (0 to 1)."""
    import numpy as np
    from PIL import Image

    h, w = light.shape
    if kind == "crumpled":
        coarse = np.asarray(Image.fromarray(rng.normal(0, 1, size=(9, 12)).astype(np.float32)).resize((w, h),
                                                                                                    Image.BICUBIC))
        light = light * (1.0 + rng.uniform(0.03, 0.06) * coarse)
        for _ in range(rng.integers(3, 6)):
            a, c = rng.uniform(0, math.pi), rng.uniform(0.15, 0.85)
            dist = (u - c) * math.cos(a) + (v - 0.5) * math.sin(a)
            light = light * (1.0 - rng.uniform(0.06, 0.14) * np.exp(-(dist / rng.uniform(0.004, 0.02)) ** 2) * (dist > 0))
        return light
    light = light * rng.uniform(0.45, 0.7)
    a, c = rng.uniform(0, 2 * math.pi), rng.uniform(0.2, 0.8)
    side = (u - c) * math.cos(a) + (v - 0.5) * math.sin(a)
    light = light * (1.0 - rng.uniform(0.2, 0.4) / (1.0 + np.exp(-side / 0.05)))
    cx, cy, rad = rng.uniform(0.2, 0.8), rng.uniform(0.2, 0.8), rng.uniform(0.05, 0.12)
    return light + rng.uniform(0.3, 0.6) * np.exp(-((u - cx) ** 2 + (v - cy) ** 2) / (2 * rad ** 2))


def _perspective(img, rng):
    """The sheet on a darker, noisy background with its corners moved, at 1.2 times the sheet's size."""
    import numpy as np
    from PIL import Image

    from app.ml.rx.page import _perspective_coeffs

    w, h = img.size
    W, H = int(w * 1.2), int(h * 1.2)
    base = np.array([rng.integers(30, 110), rng.integers(30, 100), rng.integers(20, 90)], dtype=np.float32)
    bg = base + rng.normal(0, 8, size=(H, W, 3))
    bg = Image.fromarray(np.clip(bg, 0, 255).astype(np.uint8), "RGB")
    j = 0.05
    ox, oy = (W - w) / 2, (H - h) / 2
    dst = [(ox + rng.uniform(-j, j) * w, oy + rng.uniform(-j, j) * h),
           (ox + w + rng.uniform(-j, j) * w, oy + rng.uniform(-j, j) * h),
           (ox + w + rng.uniform(-j, j) * w, oy + h + rng.uniform(-j, j) * h),
           (ox + rng.uniform(-j, j) * w, oy + h + rng.uniform(-j, j) * h)]
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    coeffs = _perspective_coeffs(src, dst)    # output (background) pixel -> sheet pixel
    warped = img.transform((W, H), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    mask = Image.new("L", img.size, 255).transform((W, H), Image.PERSPECTIVE, coeffs, Image.BILINEAR)
    bg.paste(warped, (0, 0), mask)
    return bg


def hash_seed(label: dict) -> int:
    return label["seed"] * 1000 + int(label["id"].split("_")[1]) + 7


def render_capture(label: dict):
    """The final image for one layout label: render_layout, then capture."""
    img, _ = render_layout(label)
    return capture(img, label)
