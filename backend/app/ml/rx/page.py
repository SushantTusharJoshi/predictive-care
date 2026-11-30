"""Find the paper in a photo, straighten it and even out the light (numpy and Pillow only).

    find_page(image)      -> Page or None   the paper's four corners, when the photo shows background around it
    dewarp(image, page)   -> image          the paper warped flat to a canonical width (perspective transform)
    flatten_light(image)  -> image          each channel divided by its own blurred background (shadows, folds)
    prepare_photo(image)  -> (image, page)  all three; the image unchanged in shape when no page is found

How the page is found: on a copy 400 pixels wide, a pixel is paper when it is brighter than the Otsu threshold of
the blurred brightness (the largest of the three channels, so a red banner or tinted paper counts as paper),
lowered halfway towards the background's mean. Ink holes are closed (max then min filter), the background is
flood-filled from the image border, everything it does not reach is the page, and the page's corners are the extreme points of x + y and x - y (top-left, bottom-right,
top-right, bottom-left). A page counts as found only when background shows on at least MIN_BACKGROUND_BORDER of the
image's border, the region covers MIN_AREA to MAX_AREA of the image and the background outside the corners is at
most MAX_BACKGROUND_RATIO as bright as the page inside them; otherwise the image is taken to be the
paper itself (a scan, or one of the generated forms) and the reader's fixed-layout path sees it unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass

WORK_WIDTH = 400              # width of the copy the page is searched on
CANONICAL_WIDTH = 1200        # width of the straightened page (the generated forms are 1200 x 900)
MIN_BACKGROUND_BORDER = 0.6   # share of the image border that must be background for a page to count as found
MIN_AREA, MAX_AREA = 0.2, 0.97
MAX_BACKGROUND_RATIO = 0.7    # mean brightness outside the page over inside it, at most (generated photos: 0.21-0.69;
                              # shaded flat sheets mistaken for a page: 0.75 and up)
LIGHT_SCALE = 8               # background estimate is computed at 1 / LIGHT_SCALE of the size
LIGHT_MAX = 7                 # max filter size there (wider than a pen stroke), then a blur of LIGHT_BLUR
LIGHT_BLUR = 6


@dataclass(frozen=True)
class Page:
    corners: tuple[tuple[float, float], ...]   # top-left, top-right, bottom-right, bottom-left, in image pixels
    area: float                                # share of the image the paper covers
    background_border: float                   # share of the image border that is background


def _otsu(values) -> float:
    from app.ml.rx.extract import otsu_threshold

    return otsu_threshold(values)


def paper_mask(image):
    """(mask as a bool array on the work copy, scale from work copy to image pixels, brightness of the copy)."""
    import numpy as np
    from PIL import Image, ImageFilter

    rgb = image.convert("RGB")
    scale = rgb.width / WORK_WIDTH
    small = rgb.resize((WORK_WIDTH, max(1, round(rgb.height / scale))), Image.BILINEAR)
    # brightness as the largest channel, so a red banner or coloured paper counts as paper against a dark table
    gray = Image.fromarray(np.asarray(small).max(axis=2)).filter(ImageFilter.GaussianBlur(2))
    arr = np.asarray(gray)
    if int(arr.max()) - int(arr.min()) < 30:      # flat image: nothing to separate
        return np.ones(arr.shape, dtype=bool), scale, arr
    t = _otsu(arr)
    dark = arr[arr <= t]
    # halfway between the background's mean and the Otsu split: a shaded banner or fold stays paper
    t = (float(dark.mean()) + t) / 2 if dark.size else t
    mask = Image.fromarray(((arr > t) * 255).astype(np.uint8))
    mask = mask.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9))   # close ink holes
    mask = mask.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.MaxFilter(5))   # drop thin bright bits
    return np.asarray(mask) > 127, scale, arr


def find_page(image) -> Page | None:
    """The paper's corners when the photo shows it against a background, else None."""
    import numpy as np
    from PIL import Image, ImageDraw

    mask, scale, bright = paper_mask(image)
    h, w = mask.shape
    border = np.concatenate([mask[0], mask[-1], mask[:, 0], mask[:, -1]])
    background_border = float(1.0 - border.mean())
    if background_border < MIN_BACKGROUND_BORDER:
        return None
    # the background is what is connected to the image border; everything else (paper, ink, a banner) is the page
    canvas = Image.fromarray((np.pad(~mask, 1, constant_values=True) * 128).astype(np.uint8)).copy()
    ImageDraw.floodfill(canvas, (0, 0), 255, thresh=0)   # a copy above: fromarray may share a read-only buffer
    region = (np.asarray(canvas) != 255)[1:-1, 1:-1]
    area = float(region.mean())
    if not MIN_AREA <= area <= MAX_AREA:
        return None
    ys, xs = np.nonzero(region)
    s, d = xs + ys, xs - ys
    pick = [int(np.argmin(s)), int(np.argmax(d)), int(np.argmax(s)), int(np.argmin(d))]
    quad = Image.new("L", (w, h), 0)
    ImageDraw.Draw(quad).polygon([(float(xs[i]), float(ys[i])) for i in pick], fill=255)
    inside = np.asarray(quad) > 0
    if inside.all() or not inside.any():
        return None
    # a shaded corner of the paper is not a table: the background must be much darker than the page
    if float(bright[~inside].mean()) > MAX_BACKGROUND_RATIO * float(bright[inside].mean()):
        return None
    corners = tuple((float(xs[i]) * scale, float(ys[i]) * scale) for i in pick)
    return Page(corners=corners, area=area, background_border=background_border)


def _perspective_coeffs(src, dst):
    """Pillow PERSPECTIVE coefficients mapping each output point dst[i] to the input point src[i]."""
    import numpy as np

    a, b = [], []
    for (x, y), (u, v) in zip(dst, src, strict=True):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        b += [u, v]
    return tuple(float(c) for c in np.linalg.solve(np.asarray(a, float), np.asarray(b, float)))


def dewarp(image, page: Page, width: int = CANONICAL_WIDTH):
    """The paper warped flat: output width `width`, height from the mean side lengths of the quadrilateral."""
    import math

    from PIL import Image

    tl, tr, br, bl = page.corners
    top, bottom = math.dist(tl, tr), math.dist(bl, br)
    left, right = math.dist(tl, bl), math.dist(tr, br)
    height = max(1, round(width * (left + right) / max(top + bottom, 1.0)))
    dst = [(0, 0), (width, 0), (width, height), (0, height)]
    coeffs = _perspective_coeffs([tl, tr, br, bl], dst)
    return image.convert("RGB").transform((width, height), Image.PERSPECTIVE, coeffs, Image.BICUBIC,
                                          fillcolor=(255, 255, 255))


def flatten_light(image):
    """Each channel divided by an estimate of the bare paper under it, so shadows and fold shading turn white.

    The paper estimate is a max filter (wider than a pen stroke, so ink is replaced by the paper around it) and a
    blur, at 1 / LIGHT_SCALE of the size. Ink keeps its contrast against the paper next to it.
    """
    import numpy as np
    from PIL import Image, ImageFilter

    rgb = image.convert("RGB")
    small = rgb.resize((max(1, rgb.width // LIGHT_SCALE), max(1, rgb.height // LIGHT_SCALE)), Image.BILINEAR)
    bg = small.filter(ImageFilter.MaxFilter(LIGHT_MAX)).filter(ImageFilter.GaussianBlur(LIGHT_BLUR))
    bg = np.asarray(bg.resize(rgb.size, Image.BILINEAR), dtype=np.float32)
    out = np.asarray(rgb, dtype=np.float32) / np.maximum(bg, 1.0) * 250.0
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB")


def prepare_photo(image, width: int = CANONICAL_WIDTH):
    """(straightened, light-flattened page, the Page found or None). Without a page the whole image is flattened
    and scaled to `width`."""
    from PIL import Image

    rgb = image.convert("RGB")
    page = find_page(rgb)
    flat = dewarp(rgb, page, width) if page is not None else rgb.resize(
        (width, max(1, round(rgb.height * width / rgb.width))), Image.BICUBIC)
    return flatten_light(flat), page
