"""Prescription image classification (stage B2).

    POST /prescriptions/classify   pharmacist, physician (classify_prescriptions)

The body is the image itself (Content-Type image/png, image/jpeg or image/webp), at most 5 MB. It is read into memory in
chunks and refused as soon as it passes the limit, so nothing is spooled to disk, and it is never stored: the
bytes are dropped when the response is sent. The file signature must match the declared type, and Pillow must
open it as a PNG, JPEG or WebP of at most MAX_PIXELS.

The answer comes from app.ml.rx.classifier.default_chain(): Amazon Nova once configured, the local trained
reader plus rules otherwise. The answer carries each field's status (read, unsure or unreadable, with the
reader's confidence) so the page can say which fields to check on the paper. Each success writes one audit row with the label, confidence, whether a pharmacist
must review it, provider, byte count and format, never the image or the fields read from it. The path is in
PHI_PATHS, so refused and failed calls are audited by the middleware in main.py.

Synthetic data only: the rules' dose table is illustrative, not clinical guidance.
"""
import io

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from app.data import database_pg as db
from app.services.auth import require_role, roles_with
from app.services.rate_limit import WRITE, limiter

router = APIRouter(tags=["prescriptions"])

MAX_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 16_000_000
SIGNATURES = {"image/png": (b"\x89PNG\r\n\x1a\n", "PNG"), "image/jpeg": (b"\xff\xd8\xff", "JPEG"),
              "image/webp": (b"RIFF", "WEBP")}   # phone photos are often WebP; bytes 8 to 12 must read WEBP too
UNSUPPORTED = "Upload a PNG, JPEG or WebP image (Content-Type image/png, image/jpeg or image/webp)"
DISCLAIMER = ("Synthetic prescriptions only. The dose limits are illustrative, not clinical guidance; a "
              "pharmacist or physician makes every decision.")


async def read_limited(request: Request, limit: int = MAX_BYTES) -> bytes:
    """The request body, refused with 413 as soon as it is longer than limit (checked before and while reading)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, f"Image is larger than {limit // (1024 * 1024)} MB")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > limit:
            raise HTTPException(413, f"Image is larger than {limit // (1024 * 1024)} MB")
    return bytes(buf)


def check_image(data: bytes, content_type: str) -> str:
    """The image format if data is a PNG, JPEG or WebP matching content_type; HTTPException otherwise."""
    if content_type not in SIGNATURES:
        raise HTTPException(415, UNSUPPORTED)
    if not data:
        raise HTTPException(400, "The image is empty")
    magic, fmt = SIGNATURES[content_type]
    if not data.startswith(magic) or (fmt == "WEBP" and data[8:12] != b"WEBP"):
        raise HTTPException(415, "The file content is not the declared image type")
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.format != fmt:
                raise HTTPException(415, "The file content is not the declared image type")
            if im.width * im.height > MAX_PIXELS:
                raise HTTPException(413, "The image has too many pixels")
            im.verify()
    except HTTPException:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise HTTPException(400, "The image could not be read") from None
    return fmt.lower()


def get_classifier():
    """The classifier chain; a dependency so tests can swap it."""
    from app.ml.rx.classifier import default_chain

    return default_chain()


@router.post("/prescriptions/classify")
@limiter.limit(WRITE)
async def classify_prescription(
    request: Request,
    user=Depends(require_role(roles_with("classify_prescriptions"), permission="classify_prescriptions")),
    classifier=Depends(get_classifier),
):
    """Classify one prescription image: label, calibrated confidence, reasons and the fields read."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in SIGNATURES:
        raise HTTPException(415, UNSUPPORTED)
    data = await read_limited(request)
    fmt = check_image(data, content_type)
    result = await run_in_threadpool(classifier.classify, data)
    await db.log_audit(user["username"], user["role"], "classify_prescription", "prescriptions/classify",
                       details={"outcome": "allowed", "label": result.label, "confidence": result.confidence,
                                "abstained": result.abstained, "needs_review": result.needs_review,
                                "provider": result.provider, "path": result.path,
                                "fallback": result.fallback_reason, "bytes": len(data), "format": fmt})
    return {
        "label": result.label,
        "confidence": result.confidence,
        "reasons": result.reasons,
        "fields": result.fields,
        "field_confidence": result.field_confidence,
        "abstained": result.abstained,
        "needs_review": result.needs_review,
        "review_reasons": result.review_reasons,
        "rereads": result.rereads,
        "field_status": result.field_status,
        "path": result.path,
        "page_found": result.page_found,
        "cross_check": result.cross_check,
        "provider": result.provider,
        "synthetic": True,
        "disclaimer": DISCLAIMER,
    }
