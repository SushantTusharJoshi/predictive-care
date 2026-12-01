"""Draw one synthetic prescription image from its label (Pillow and numpy, imported by the caller's process only).

Fonts: by default only Pillow's bundled default font (Aileron, via ImageFont.load_default). The handwriting style is
that same font drawn glyph by glyph with seeded jitter in size, angle and baseline, in blue ink, so nothing is
downloaded. A label whose render options carry "font" (a file in fonts/, see fonts/README.md) writes its
handwritten values with that handwriting font instead (font_text: per-glyph jitter on top, scaled by "jitter"),
optionally with its own "paper", "ink" and "date_text". Without those keys the drawing is exactly as before.
"""
import random
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from app.data.prescriptions.spec import CLINIC

WIDTH, HEIGHT = 1200, 900
PAPER = (250, 248, 240)
INK_PRINT = (25, 25, 30)
INK_HAND = (20, 40, 140)
RED = (190, 30, 30)
MARK = "SYNTHETIC - NOT A VALID PRESCRIPTION"

FREQ_TEXT = {"once_daily": ["once daily", "daily", "once a day"], "twice_daily": ["twice daily", "BID", "two times a day"]}
ROUTE_TEXT = {"oral": ["by mouth", "orally", "PO"]}
DATE_FORMATS = ["%m/%d/%Y", "%b %d, %Y", "%Y-%m-%d"]
FONT_DIR = Path(__file__).with_name("fonts")
# Jitter scale per legibility level (font_text): size, angle, baseline and spacing noise grow with it
JITTER = {"clear": 0.5, "average": 1.0, "messy": 1.8, "illegible_scrawl": 3.0}


def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(size=size)


# ---------------------------------------------------------------- handwriting fonts

@dataclass(frozen=True)
class FontHand:
    """A handwriting font file (name in FONT_DIR), the jitter scale, the ink colour, a stroke width (a felt pen is
    1) and an ink opacity (pencil is lighter)."""
    font: str
    jitter: float = 1.0
    ink: tuple = INK_HAND
    stroke: int = 0
    alpha: float = 1.0


@lru_cache(maxsize=512)
def _ttf(name: str, size: int) -> ImageFont.FreeTypeFont:
    """A handwriting font laid out with Pillow's BASIC engine, so the pixels do not depend on whether raqm is
    installed (the image manifests record the Pillow and FreeType versions)."""
    return ImageFont.truetype(str(FONT_DIR / name), size, layout_engine=ImageFont.Layout.BASIC)


@lru_cache(maxsize=64)
def font_scale(name: str) -> float:
    """Pixel size of the font that makes its "x" and "0" as tall as the default font's, so every handwriting font
    fills a field about as much as the default font at the same size."""
    def height(font) -> float:
        boxes = [font.getbbox(c, anchor="ls") for c in "x0"]
        return sum(b[3] - b[1] for b in boxes) / len(boxes)

    return height(_font(100)) / max(1.0, height(_ttf(name, 100)))


def font_text(img: Image.Image, xy: tuple[int, int], text: str, size: int, rng: random.Random,
              hand: FontHand) -> tuple[int, list[tuple[float, float, str]]]:
    """Write text with a handwriting font glyph by glyph, each glyph jittered in size, angle, baseline and advance
    (scaled by hand.jitter), on a baseline that drifts slightly; return the x where it ends and the glyph centres
    (x, y, char), spaces included."""
    j = hand.jitter
    x0, y = xy
    x = float(x0)
    base = size * font_scale(hand.font)
    baseline = y + 0.8 * size
    drift = rng.uniform(-0.012, 0.012) * j
    glyphs: list[tuple[float, float, str]] = []
    for ch in text:
        font = _ttf(hand.font, max(8, int(base * rng.uniform(1 - 0.06 * j, 1 + 0.06 * j))))
        if ch == " ":
            adv = font.getlength(" ") * rng.uniform(1 - 0.1 * j, 1 + 0.25 * j)
            glyphs.append((x + adv / 2, baseline - 0.3 * size, ch))
            x += max(2.0, adv)
            continue
        left, top, right, bottom = font.getbbox(ch, anchor="ls", stroke_width=hand.stroke)
        if right <= left:
            x += font.getlength(ch)
            continue
        pad = int(0.3 * size) + 4
        tile = Image.new("L", (right - left + 2 * pad, bottom - top + 2 * pad), 0)
        ImageDraw.Draw(tile).text((pad - left, pad - top), ch, font=font, fill=255, anchor="ls",
                                  stroke_width=hand.stroke, stroke_fill=255)
        tile = tile.rotate(rng.uniform(-4, 4) * j, resample=Image.BICUBIC)
        if hand.alpha < 1.0:
            tile = tile.point(lambda v, a=hand.alpha: int(v * a))
        px = int(round(x + left - pad))
        py = int(round(baseline + top - pad + rng.uniform(-1.5, 1.5) * j + drift * (x - x0)))
        img.paste(tuple(hand.ink), (px, py), tile)
        box = tile.getbbox()
        if box:
            glyphs.append((px + (box[0] + box[2]) / 2, py + (box[1] + box[3]) / 2, ch))
        x += font.getlength(ch) * rng.uniform(1 - 0.06 * j, 1 + 0.03 * j)
    return int(round(x)), glyphs


def hand_of(opts: dict) -> FontHand | None:
    """The FontHand a label's options ask for, or None for the default drawing."""
    if not opts.get("font"):
        return None
    return FontHand(opts["font"], float(opts.get("jitter", 1.0)), tuple(opts.get("ink", INK_HAND)),
                    int(opts.get("stroke", 0)), float(opts.get("alpha", 1.0)))


def _hand(draw: ImageDraw.ImageDraw, img: Image.Image, xy: tuple[int, int], text: str, size: int,
          rng: random.Random) -> int:
    """Write text glyph by glyph with jitter; return the x where the text ends."""
    x, y = xy
    slant = rng.uniform(-6, 2)
    for ch in text:
        s = max(10, int(size * rng.uniform(0.88, 1.12)))
        font = _font(s)
        if ch == " ":
            x += int(font.getlength(" ") * rng.uniform(0.9, 1.4))
            continue
        w = int(font.getlength(ch)) + 8
        tile = Image.new("L", (w + 8, s + 16), 0)
        ImageDraw.Draw(tile).text((4, 4), ch, font=font, fill=255, stroke_width=rng.choice([0, 1]),
                                  stroke_fill=255)
        tile = tile.rotate(slant + rng.uniform(-7, 7), resample=Image.BICUBIC, expand=True)
        img.paste(INK_HAND, (x, y + rng.randint(-3, 3) + (size - s)), tile)
        x += int(font.getlength(ch) * rng.uniform(0.86, 1.0))
    return x


def _write(draw, img, xy, text, size, style, rng, fill=INK_PRINT) -> int:
    if isinstance(style, FontHand):
        return font_text(img, xy, text, size, rng, style)[0]
    if style == "handwritten":
        return _hand(draw, img, xy, text, size, rng)
    draw.text(xy, text, font=_font(size), fill=fill)
    return xy[0] + int(_font(size).getlength(text))


def _scribble(draw, x: int, y: int, width: int, height: int, rng: random.Random, color) -> int:
    """Illegible loops where a value should be."""
    pts, steps = [], 40
    for k in range(steps + 1):
        px = x + width * k / steps
        py = y + height / 2 + rng.uniform(-height / 2, height / 2) * (1 if k % 2 else -0.6)
        pts.append((px, py))
    draw.line(pts, fill=color, width=3, joint="curve")
    return x + width


def _stamp(img: Image.Image, rng: random.Random) -> None:
    layer = Image.new("RGBA", (360, 150), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    color = (RED[0], RED[1], RED[2], 170)
    d.rectangle((4, 4, 355, 145), outline=color, width=5)
    d.rectangle((14, 14, 345, 135), outline=color, width=2)
    d.text((180, 52), "EXAMPLE VALLEY", font=_font(30), fill=color, anchor="mm")
    d.text((180, 98), "SYNTHETIC CLINIC", font=_font(30), fill=color, anchor="mm")
    layer = layer.rotate(rng.uniform(-18, 18), resample=Image.BICUBIC, expand=True)
    img.paste(layer, (rng.randint(720, 800), rng.randint(600, 680)), layer)


def render(label: dict) -> Image.Image:
    """Return the RGB image for one label; the drawing randomness is seeded from the label's seed and id."""
    rng = random.Random(f"{label['seed']}-{label['id']}")
    opts, f, true = label["render"], label["fields"], label["true_values"]
    style = hand_of(opts) or opts["style"]
    hand_color = style.ink if isinstance(style, FontHand) else INK_HAND if style == "handwritten" else INK_PRINT
    img = Image.new("RGB", (WIDTH, HEIGHT), tuple(opts.get("paper", PAPER)))
    draw = ImageDraw.Draw(img)

    # Watermark behind everything
    wm = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    ImageDraw.Draw(wm).text((WIDTH // 2, HEIGHT // 2), "SYNTHETIC", font=_font(170), fill=(200, 60, 60, 38),
                            anchor="mm")
    wm = wm.rotate(28, resample=Image.BICUBIC)
    img.paste(wm, (0, 0), wm)

    # Banner and clinic header
    draw.rectangle((0, 0, WIDTH, 56), fill=RED)
    draw.text((WIDTH // 2, 28), MARK, font=_font(30), fill=(255, 255, 255), anchor="mm", stroke_width=1,
              stroke_fill=(255, 255, 255))
    clinic, address, phone = CLINIC
    draw.text((60, 76), clinic, font=_font(34), fill=INK_PRINT)
    draw.text((60, 118), f"{address}   Tel {phone}", font=_font(20), fill=INK_PRINT)
    draw.text((60, 146), f"{f['prescriber']}   Synthetic prescriber ID {label['prescriber_id']}", font=_font(20),
              fill=INK_PRINT)
    draw.line((60, 180, WIDTH - 60, 180), fill=INK_PRINT, width=2)

    # Patient block: printed labels, values printed or handwritten
    rows = [
        ("Patient:", label["patient"], 200),
        ("Patient ID:", label["patient_id"], 245),
        ("Allergies:", label["allergies"], 290),
        ("Date:", opts.get("date_text") or _date_text(f["date"], rng), 335),
    ]
    for caption, value, y in rows:
        draw.text((60, y), caption, font=_font(22), fill=INK_PRINT)
        _write(draw, img, (210, y - 4), value, 28, style, rng, hand_color)

    draw.text((60, 395), "Rx", font=_font(80), fill=INK_PRINT)

    # Drug line
    y = 420
    x = _write(draw, img, (200, y), true["drug_name"].capitalize(), 36, style, rng, hand_color)
    if f["strength"] is not None:
        x = _write(draw, img, (x + 16, y), f["strength"], 36, style, rng, hand_color)
    elif style == "printed":
        draw.text((x + 16, y + 6), "Strength: ________", font=_font(26), fill=INK_PRINT)
        x += 260
    _write(draw, img, (x + 16, y), "tablet", 36, style, rng, hand_color)

    # Sig line: Take <dose> <route> <frequency>
    y = 500
    draw.text((200, y + 4), "Sig:", font=_font(24), fill=INK_PRINT)
    x = _write(draw, img, (260, y), "Take", 32, style, rng, hand_color)
    if f["dose"] is None:
        x = _scribble(draw, x + 14, y + 2, 120, 30, rng, hand_color)
    else:
        x = _write(draw, img, (x + 14, y), true["dose"], 32, style, rng, hand_color)
    route = rng.choice(ROUTE_TEXT.get(true["route"], [true["route"]]))
    freq = rng.choice(FREQ_TEXT[true["frequency"]])
    _write(draw, img, (x + 14, y), f"{route} {freq}", 32, style, rng, hand_color)

    # Quantity, optionally with a crossed-out first attempt
    y = 570
    draw.text((200, y + 4), "Disp:", font=_font(24), fill=INK_PRINT)
    x = 280
    if opts["crossed_out"]:
        wrong = f"{true['quantity'] + rng.choice([30, 60, 90])} tablets"
        end = _write(draw, img, (x, y), wrong, 32, style, rng, hand_color)
        draw.line((x - 4, y + 20, end + 4, y + 14), fill=hand_color, width=4)
        draw.line((x - 4, y + 12, end + 4, y + 22), fill=hand_color, width=3)
        x = end + 24
    _write(draw, img, (x, y), f"{true['quantity']} tablets", 32, style, rng, hand_color)

    y = 630
    draw.text((200, y + 4), "Refills:", font=_font(24), fill=INK_PRINT)
    _write(draw, img, (300, y), str(true["refills"]), 32, style, rng, hand_color)

    # Signature: a fictional scribble, never a real signature
    draw.line((200, 760, 640, 760), fill=INK_PRINT, width=1)
    draw.text((200, 768), "Prescriber signature (synthetic)", font=_font(18), fill=INK_PRINT)
    _scribble(draw, 220, 712, 300, 40, rng, style.ink if isinstance(style, FontHand) else INK_HAND)

    draw.text((60, 830), "Valid for 1 year from the date written. " + MARK + ". For model evaluation only.",
              font=_font(18), fill=RED)

    if opts["stamp"]:
        _stamp(img, rng)
    return _degrade(img, opts, label)


def _date_text(iso: str, rng: random.Random) -> str:
    from datetime import date

    return date.fromisoformat(iso).strftime(rng.choice(DATE_FORMATS))


def _degrade(img: Image.Image, opts: dict, label: dict) -> Image.Image:
    if opts["rotation_deg"]:
        img = img.rotate(opts["rotation_deg"], resample=Image.BICUBIC, fillcolor=tuple(opts.get("paper", PAPER)))
    if opts["blur_radius"]:
        img = img.filter(ImageFilter.GaussianBlur(opts["blur_radius"]))
    if opts["low_contrast"]:
        img = ImageEnhance.Contrast(img).enhance(0.45)
        img = ImageEnhance.Brightness(img).enhance(1.08)
    if opts["noise"]:
        gen = np.random.default_rng(hash_seed(label))
        arr = np.asarray(img, dtype=np.int16)
        arr = arr + gen.normal(0, opts["noise"], size=(HEIGHT, WIDTH, 1)).astype(np.int16)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")
    return img


def hash_seed(label: dict) -> int:
    """A stable integer seed for numpy (Python's hash() of a str changes between runs)."""
    return label["seed"] * 1000 + int(label["id"].split("_")[1])
