"""POST /prescriptions/classify (app/routers/prescriptions.py): roles, upload checks, audit, rate limit.

The classifier is replaced by a fake through the get_classifier dependency, so these tests check the route, not
the model (tests/test_rx_classifier.py and tests/test_rx_reader.py cover that). Needs Pillow (test-rx job).
"""
import io
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("PIL")

from PIL import Image  # noqa: E402

from app.main import app  # noqa: E402
from app.ml.rx.classifier import RxResult  # noqa: E402
from app.routers import prescriptions as rx  # noqa: E402
from tests.conftest import auth_header  # noqa: E402

URL = "/prescriptions/classify"


class FakeClassifier:
    name = "fake"

    def __init__(self):
        self.seen: list[bytes] = []

    def classify(self, image: bytes) -> RxResult:
        self.seen.append(image)
        return RxResult(label="valid", confidence=0.93, reasons=["all checks passed"],
                        fields={"drug_name": "metformin", "date": "2026-10-01"}, provider="local",
                        field_confidence={"date": 0.99},
                        field_status={"date": {"status": "read", "confidence": 0.99},
                                      "drug_name": {"status": "unsure", "confidence": 0.4}})


@pytest.fixture
def fake():
    clf = FakeClassifier()
    app.dependency_overrides[rx.get_classifier] = lambda: clf
    yield clf
    app.dependency_overrides.pop(rx.get_classifier, None)


def _login(client, username: str) -> dict:
    return auth_header(client.post("/auth/login", json={"username": username, "password": username}).json()["token"])


def _image(fmt: str = "PNG", size=(40, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, (250, 248, 240)).save(buf, format=fmt)
    return buf.getvalue()


def _post(client, headers: dict, data: bytes, content_type: str = "image/png"):
    return client.post(URL, content=data, headers={**headers, "Content-Type": content_type})


@pytest.mark.parametrize("username", ["pharmacist", "ph.chen", "physician", "dr.patel"])
def test_pharmacist_and_physician_classify_and_the_audit_has_no_image(client, fake, username):
    data = _image()
    with patch("app.data.database_pg.log_audit", new=AsyncMock()) as audit:
        resp = _post(client, _login(client, username), data)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["label"] == "valid" and body["confidence"] == 0.93 and body["reasons"] == ["all checks passed"]
    assert body["fields"]["drug_name"] == "metformin" and body["synthetic"] is True
    assert "not clinical guidance" in body["disclaimer"]
    assert fake.seen == [data]
    assert audit.await_count == 1
    args, kwargs = audit.await_args.args, audit.await_args.kwargs
    assert args[2:4] == ("classify_prescription", "prescriptions/classify")
    assert body["needs_review"] is False and body["review_reasons"] == [] and body["rereads"] == []
    assert kwargs["details"] == {"outcome": "allowed", "label": "valid", "confidence": 0.93, "abstained": False,
                                 "needs_review": False, "provider": "local", "path": "fixed", "fallback": None,
                                 "bytes": len(data), "format": "png"}
    # each field's status reaches the page; the audit row never holds it
    assert body["field_status"]["drug_name"] == {"status": "unsure", "confidence": 0.4}
    assert body["path"] == "fixed" and body["page_found"] is False and body["cross_check"] is None
    assert "unsure" not in repr(audit.await_args)
    # neither the image nor the fields read from it reach the audit row
    assert "metformin" not in repr(audit.await_args) and "\\x89PNG" not in repr(audit.await_args)


def test_webp_is_accepted_and_its_signature_checked(client, fake):
    headers = _login(client, "pharmacist")
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        assert _post(client, headers, _image("WEBP"), "image/webp").status_code == 200
        # RIFF but not WebP inside (a WAV header)
        assert _post(client, headers, b"RIFF\0\0\0\0WAVEfmt " + b"\0" * 64, "image/webp").status_code == 415
        assert _post(client, headers, _image("PNG"), "image/webp").status_code == 415


def test_jpeg_is_accepted(client, fake):
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        resp = _post(client, _login(client, "pharmacist"), _image("JPEG"), "image/jpeg")
    assert resp.status_code == 200 and len(fake.seen) == 1


@pytest.mark.parametrize("username", ["nurse", "coordinator", "admin", "patient1"])
def test_other_roles_are_refused(client, fake, username, refusals):
    headers = _login(client, username)   # the login writes its own audit row
    with patch("app.data.database_pg.log_audit", new=AsyncMock()) as route_audit:
        resp = _post(client, headers, _image())
    assert resp.status_code == 403
    assert fake.seen == [] and route_audit.await_count == 0
    # the refusal is audited by the middleware in main.py, since /prescriptions is a PHI path
    [refused] = refusals.rows
    assert refused["details"]["outcome"] == "denied"


def test_no_token_is_401(client, fake):
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        assert _post(client, {}, _image()).status_code == 401
    assert fake.seen == []


@pytest.mark.parametrize("content_type", ["application/pdf", "image/gif", "text/plain", ""])
def test_only_png_jpeg_and_webp_content_types(client, fake, content_type):
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        resp = _post(client, _login(client, "pharmacist"), _image(), content_type)
    assert resp.status_code == 415 and fake.seen == []


def test_magic_bytes_must_match_the_declared_type(client, fake):
    headers = _login(client, "pharmacist")
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        assert _post(client, headers, _image("JPEG"), "image/png").status_code == 415
        assert _post(client, headers, _image("PNG"), "image/jpeg").status_code == 415
        assert _post(client, headers, b"GIF89a" + b"\0" * 100, "image/png").status_code == 415
        # right signature, broken file
        assert _post(client, headers, b"\x89PNG\r\n\x1a\n" + b"\0" * 64, "image/png").status_code == 400
        assert _post(client, headers, b"", "image/png").status_code in (400, 415)
    assert fake.seen == []


def test_over_5_mb_is_refused_before_classifying(client, fake):
    big = _image() + b"\0" * (rx.MAX_BYTES + 1)
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        resp = _post(client, _login(client, "pharmacist"), big)
    assert resp.status_code == 413 and fake.seen == []


def test_streamed_body_is_cut_at_the_limit_without_content_length():
    import asyncio

    class Streamed:
        headers: dict = {}

        async def stream(self):
            for _ in range(8):
                yield b"\0" * (1024 * 1024)

    with pytest.raises(rx.HTTPException) as err:
        asyncio.run(rx.read_limited(Streamed(), limit=3 * 1024 * 1024))
    assert err.value.status_code == 413


def test_too_many_pixels_is_refused(client, fake, monkeypatch):
    monkeypatch.setattr(rx, "MAX_PIXELS", 100)
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        resp = _post(client, _login(client, "pharmacist"), _image(size=(20, 20)))
    assert resp.status_code == 413 and fake.seen == []


def test_rate_limited_like_other_write_routes(client, fake):
    headers = _login(client, "pharmacist")
    data = _image()
    limit = int(rx.WRITE.split("/")[0])
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        codes = [_post(client, headers, data).status_code for _ in range(limit + 1)]
    assert codes[:limit] == [200] * limit and codes[-1] == 429


def test_the_route_never_writes_the_image_to_disk(client, fake, tmp_path, monkeypatch):
    """No temp files: the body is read from the stream into memory (not multipart, which spools to disk)."""
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with patch("app.data.database_pg.log_audit", new=AsyncMock()):
        assert _post(client, _login(client, "pharmacist"), _image(size=(900, 700))).status_code == 200
    assert list(tmp_path.iterdir()) == []
