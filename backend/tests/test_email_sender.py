"""Email senders: console, smtp against a fake server (no network), ses against a stub client."""
import logging
import smtplib

import pytest

from app.services.email_sender import (
    ConsoleEmailSender,
    EmailConfigError,
    EmailSendError,
    SesEmailSender,
    SmtpEmailSender,
    build_verification_email,
    sender_from_env,
)

LINK = "http://localhost:3000/signup/verify?token=tok_SECRET_abcdefghijklmnop"
TO = "jordan.test@example.org"
PASSWORD = "smtp-pass-do-not-leak"


def message():
    return build_verification_email(TO, LINK, 30)


def test_verification_email_copy():
    msg = build_verification_email(TO, LINK + "&x=<b>", 30)
    assert msg.subject == "Verify your PredictiveCare email"
    for body in (msg.text, msg.html):
        assert "synthetic" in body and "30 minutes" in body and "Verify" in body
    assert LINK + "&x=<b>" in msg.text
    # the link is escaped in the HTML part, so it cannot break out of the href
    assert 'href="' + LINK + '&amp;x=&lt;b&gt;"' in msg.html and "<b>\"" not in msg.html
    assert "\u2014" not in msg.text + msg.html


def test_console_returns_link_and_logs_no_secrets(caplog):
    caplog.set_level(logging.DEBUG)
    result = ConsoleEmailSender().send(message())
    assert result.provider == "console" and result.verification_link == LINK
    assert "tok_SECRET" not in caplog.text and TO not in caplog.text
    assert "to_ref=" in caplog.text


class FakeSMTP:
    """Records the SMTP conversation instead of opening a socket."""

    instances: list["FakeSMTP"] = []
    fail_connects = 0

    def __init__(self, host, port, timeout=None):
        if FakeSMTP.fail_connects:
            FakeSMTP.fail_connects -= 1
            raise smtplib.SMTPConnectError(421, b"try later")
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[str] = []
        self.sent = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append("quit")

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        assert context is not None
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(f"login:{user}")
        self.password = password

    def send_message(self, msg):
        self.calls.append("send")
        self.sent.append(msg)


@pytest.fixture(autouse=True)
def _reset_fake():
    FakeSMTP.instances = []
    FakeSMTP.fail_connects = 0


def smtp_sender(**kw):
    return SmtpEmailSender(host="smtp.example.test", port=587, sender="noreply@example.test", user="mailer",
                           password=PASSWORD, smtp_factory=FakeSMTP, **kw)


def test_smtp_builds_message_and_uses_starttls():
    result = smtp_sender().send(message())
    (smtp,) = FakeSMTP.instances
    assert (smtp.host, smtp.port, smtp.timeout) == ("smtp.example.test", 587, 10)
    assert smtp.calls == ["ehlo", "starttls", "ehlo", "login:mailer", "send", "quit"]
    (msg,) = smtp.sent
    assert msg["From"] == "noreply@example.test" and msg["To"] == TO
    assert msg["Subject"] == "Verify your PredictiveCare email"
    assert msg["Message-ID"] == result.message_id and msg["Date"]
    plain, html = msg.get_body(("plain",)).get_content(), msg.get_body(("html",)).get_content()
    assert LINK in plain and "synthetic" in plain
    assert f'href="{LINK}"' in html and "synthetic" in html
    assert result.verification_link is None


def test_smtp_retries_once_then_succeeds():
    FakeSMTP.fail_connects = 1
    smtp_sender().send(message())
    assert len(FakeSMTP.instances) == 1


def test_smtp_gives_up_after_one_retry_without_leaking(caplog):
    FakeSMTP.fail_connects = 5
    with pytest.raises(EmailSendError) as exc:
        smtp_sender().send(message())
    assert FakeSMTP.fail_connects == 3  # two attempts
    for text in (str(exc.value), caplog.text, repr(smtp_sender())):
        assert PASSWORD not in text and TO not in text and "tok_SECRET" not in text
    assert exc.value.__cause__ is None


def test_smtp_auth_failure_is_not_retried():
    class AuthFails(FakeSMTP):
        def login(self, user, password):
            raise smtplib.SMTPAuthenticationError(535, f"bad {password}".encode())

    sender = SmtpEmailSender(host="h", port=587, sender="a@example.test", user="u", password=PASSWORD,
                             smtp_factory=AuthFails)
    with pytest.raises(EmailSendError) as exc:
        sender.send(message())
    assert str(exc.value) == "smtp send failed: SMTPAuthenticationError"
    assert len(AuthFails.instances) == 1


class StubSes:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    def send_email(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return {"MessageId": "ses-msg-1"}


def test_ses_sends_simple_text_email():
    stub = StubSes()
    result = SesEmailSender("noreply@example.test", configuration_set="onboarding",
                            client_factory=lambda: stub).send(message())
    assert result.message_id == "ses-msg-1" and result.verification_link is None
    (call,) = stub.calls
    assert call["FromEmailAddress"] == "noreply@example.test"
    assert call["Destination"] == {"ToAddresses": [TO]}
    assert call["ConfigurationSetName"] == "onboarding"
    assert LINK in call["Content"]["Simple"]["Body"]["Text"]["Data"]
    assert f'href="{LINK}"' in call["Content"]["Simple"]["Body"]["Html"]["Data"]


def test_ses_error_exposes_only_the_code():
    class FakeClientError(Exception):
        response = {"Error": {"Code": "MessageRejected", "Message": f"key AKIAEXAMPLE {TO}"}}

    with pytest.raises(EmailSendError) as exc:
        SesEmailSender("a@example.test", client_factory=lambda: StubSes(FakeClientError("boom"))).send(message())
    assert str(exc.value) == "ses send failed: MessageRejected" and exc.value.__cause__ is None


def test_ses_client_has_timeouts_and_one_retry(monkeypatch):
    boto3 = pytest.importorskip("boto3")
    seen = {}

    def fake_client(service, region_name=None, config=None):
        seen.update(service=service, region=region_name, config=config)
        return StubSes()

    monkeypatch.setattr(boto3, "client", fake_client)
    SesEmailSender("a@example.test", region="us-east-1").send(message())
    assert seen["service"] == "sesv2" and seen["region"] == "us-east-1"
    assert seen["config"].connect_timeout == 5 and seen["config"].read_timeout == 10
    assert seen["config"].retries["total_max_attempts"] == 2


def test_sender_from_env():
    assert isinstance(sender_from_env({}), ConsoleEmailSender)
    smtp = sender_from_env({"EMAIL_PROVIDER": "smtp", "SMTP_HOST": "h", "SMTP_PORT": "2525",
                            "SMTP_USER": "u", "SMTP_PASSWORD": PASSWORD, "EMAIL_FROM": "a@example.test"})
    assert isinstance(smtp, SmtpEmailSender) and smtp.port == 2525
    assert isinstance(sender_from_env({"EMAIL_PROVIDER": "ses", "EMAIL_FROM": "a@example.test"}), SesEmailSender)


@pytest.mark.parametrize("env", [
    {"EMAIL_PROVIDER": "smtp", "SMTP_PASSWORD": PASSWORD},
    {"EMAIL_PROVIDER": "smtp", "SMTP_HOST": "h", "EMAIL_FROM": "a@example.test", "SMTP_PORT": "x", "SMTP_PASSWORD": PASSWORD},
    {"EMAIL_PROVIDER": "ses"},
    {"EMAIL_PROVIDER": "pigeon"},
])
def test_sender_from_env_errors_name_variables_not_values(env):
    with pytest.raises(EmailConfigError) as exc:
        sender_from_env(env)
    assert PASSWORD not in str(exc.value)
