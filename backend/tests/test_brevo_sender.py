"""Brevo HTTPS API sender: payload, success, permanent and retryable failures, no secrets in errors."""
import logging

import pytest

from app.services.email_sender import (
    BrevoApiEmailSender,
    EmailConfigError,
    EmailSendError,
    build_verification_email,
    sender_from_env,
)

KEY = "xkeysib-test-not-real"


class _Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self._body = body or {}

    def json(self):
        return self._body


def _msg():
    return build_verification_email("patient@example.test", "https://app.test/signup/verify?token=abc", 30)


def test_payload_shape():
    s = BrevoApiEmailSender(api_key=KEY, sender="from@example.test")
    body = s.payload(_msg())
    assert body["sender"] == {"name": "PredictiveCare", "email": "from@example.test"}
    assert body["to"] == [{"email": "patient@example.test"}]
    assert body["subject"] and body["textContent"]


def test_success_returns_message_id():
    calls = []
    s = BrevoApiEmailSender(api_key=KEY, sender="from@example.test",
                            post=lambda url, body, key: calls.append((url, key)) or _Resp(201, {"messageId": "<m1>"}))
    res = s.send(_msg())
    assert res.provider == "brevo" and res.message_id == "<m1>"
    assert calls == [("https://api.brevo.com/v3/smtp/email", KEY)]


def test_permanent_4xx_does_not_retry_and_hides_key(caplog):
    calls = []
    s = BrevoApiEmailSender(api_key=KEY, sender="from@example.test",
                            post=lambda url, body, key: calls.append(1) or _Resp(401, {"message": KEY}))
    with caplog.at_level(logging.INFO), pytest.raises(EmailSendError) as err:
        s.send(_msg())
    assert len(calls) == 1
    assert KEY not in str(err.value) and KEY not in caplog.text


def test_5xx_retries_once():
    calls = []
    s = BrevoApiEmailSender(api_key=KEY, sender="from@example.test",
                            post=lambda url, body, key: calls.append(1) or _Resp(503))
    with pytest.raises(EmailSendError):
        s.send(_msg())
    assert len(calls) == 2


def test_env_selects_brevo_and_reports_missing_names_only():
    assert isinstance(sender_from_env({"EMAIL_PROVIDER": "brevo", "BREVO_API_KEY": KEY,
                                       "EMAIL_FROM": "from@example.test"}), BrevoApiEmailSender)
    with pytest.raises(EmailConfigError) as err:
        sender_from_env({"EMAIL_PROVIDER": "brevo"})
    assert "BREVO_API_KEY" in str(err.value)
