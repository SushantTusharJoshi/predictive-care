"""Outbound email for patient onboarding.

EMAIL_PROVIDER picks the sender:
  console (default)  logs a redacted line and hands the verification link back to the caller
  smtp               stdlib smtplib with STARTTLS (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, EMAIL_FROM)
  ses                Amazon SES v2 send_email (EMAIL_FROM, AWS_REGION, optional SES_CONFIGURATION_SET)
  brevo              Brevo transactional email API over HTTPS (BREVO_API_KEY, EMAIL_FROM, optional EMAIL_FROM_NAME),
                     for hosts that block outbound SMTP ports

Every sender uses a timeout and retries once. Failures raise EmailSendError with the
provider name and the error class only, so no host response, credential or address
ends up in a log line or an HTTP body.
"""
from __future__ import annotations

import hashlib
import html
import logging
import os
import smtplib
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any, Protocol

logger = logging.getLogger(__name__)

SEND_TIMEOUT_S = 10
SEND_ATTEMPTS = 2  # the first try and one retry


class EmailSendError(RuntimeError):
    """A send failed. The message names the provider and error class, never secrets."""


class EmailConfigError(ValueError):
    """The provider is unknown or a required variable is missing (names only, no values)."""


@dataclass(frozen=True)
class VerificationEmail:
    to: str
    subject: str
    text: str
    link: str
    html: str = ""


@dataclass(frozen=True)
class SendResult:
    provider: str
    message_id: str | None = None
    # Only the console sender fills this, so a demo UI can show the link on screen.
    verification_link: str | None = None


def email_ref(email: str) -> str:
    """A short, stable pseudonym for an address, for logs and audit rows."""
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:12]


VERIFY_SUBJECT = "Verify your PredictiveCare email"
DEMO_DISCLAIMER = ("PredictiveCare is a demo. Every patient record in it is synthetic (generated data, "
                   "not a real person), and nothing in it is medical advice.")


def build_verification_email(to: str, link: str, minutes: int) -> VerificationEmail:
    text = (
        "Verify your email to open your PredictiveCare demo patient portal.\n\n"
        "Open this link, then press Verify on the page:\n"
        f"{link}\n\n"
        f"The link works once and expires in {minutes} minutes. "
        "If you did not ask for this, ignore this message.\n\n"
        f"{DEMO_DISCLAIMER}\n"
    )
    href = html.escape(link, quote=True)
    body = (
        '<!doctype html><html lang="en"><body style="font-family:Arial,sans-serif;color:#1f2937;'
        'line-height:1.5;max-width:560px">'
        "<h1 style=\"font-size:20px\">Verify your PredictiveCare email</h1>"
        "<p>Open the link below, then press <strong>Verify</strong> on the page to open your demo "
        "patient portal.</p>"
        f'<p><a href="{href}" style="display:inline-block;background:#2563eb;color:#ffffff;'
        f'padding:10px 18px;border-radius:6px;text-decoration:none">Verify my email</a></p>'
        f'<p style="font-size:13px">Or paste this address into your browser:<br>{href}</p>'
        f"<p style=\"font-size:13px\">The link works once and expires in {minutes} minutes. "
        "If you did not ask for this, ignore this message.</p>"
        f'<p style="font-size:12px;color:#6b7280">{html.escape(DEMO_DISCLAIMER)}</p>'
        "</body></html>"
    )
    return VerificationEmail(to=to, subject=VERIFY_SUBJECT, text=text, link=link, html=body)


class EmailSender(Protocol):
    name: str

    def send(self, message: VerificationEmail) -> SendResult: ...


class ConsoleEmailSender:
    """Demo sender: logs who (redacted) and what subject, returns the link to the caller."""

    name = "console"

    def send(self, message: VerificationEmail) -> SendResult:
        # The link carries the token, so it is returned, not logged.
        logger.info("email.console to_ref=%s subject=%r", email_ref(message.to), message.subject)
        return SendResult(provider=self.name, verification_link=message.link)


class SmtpEmailSender:
    name = "smtp"

    def __init__(self, host: str, port: int, sender: str, user: str = "", password: str = "",
                 timeout: float = SEND_TIMEOUT_S, smtp_factory: Callable[..., Any] | None = None):
        self.host = host
        self.port = port
        self.sender = sender
        self.user = user
        self._password = password
        self.timeout = timeout
        self._smtp_factory = smtp_factory or smtplib.SMTP

    def __repr__(self) -> str:
        return f"SmtpEmailSender(host={self.host!r}, port={self.port}, user_set={bool(self.user)})"

    def build_message(self, message: VerificationEmail) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.sender
        msg["To"] = message.to
        msg["Subject"] = message.subject
        msg["Date"] = formatdate(localtime=False)
        msg["Message-ID"] = make_msgid(domain=self.sender.rpartition("@")[2] or None)
        msg.set_content(message.text)
        if message.html:
            msg.add_alternative(message.html, subtype="html")
        return msg

    def _send_once(self, msg: EmailMessage) -> None:
        with self._smtp_factory(self.host, self.port, timeout=self.timeout) as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            if self.user:
                smtp.login(self.user, self._password)
            smtp.send_message(msg)

    def send(self, message: VerificationEmail) -> SendResult:
        msg = self.build_message(message)
        last: BaseException | None = None
        for attempt in range(1, SEND_ATTEMPTS + 1):
            try:
                self._send_once(msg)
                logger.info("email.smtp sent to_ref=%s attempt=%d", email_ref(message.to), attempt)
                return SendResult(provider=self.name, message_id=msg["Message-ID"])
            except (smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused,
                    smtplib.SMTPSenderRefused, smtplib.SMTPNotSupportedError) as exc:
                # Permanent: retrying will not help.
                last = exc
                break
            except (smtplib.SMTPException, OSError) as exc:
                last = exc
                logger.warning("email.smtp attempt=%d failed error=%s", attempt, type(exc).__name__)
        raise EmailSendError(f"smtp send failed: {type(last).__name__}") from None


class SesEmailSender:
    name = "ses"

    def __init__(self, sender: str, region: str = "", configuration_set: str = "",
                 client_factory: Callable[[], Any] | None = None):
        self.sender = sender
        self.region = region
        self.configuration_set = configuration_set
        self._client_factory = client_factory
        self._client = None

    def _get_client(self):
        if self._client is None:
            if self._client_factory is not None:
                self._client = self._client_factory()
            else:
                import boto3  # lazy: only an ses deployment needs boto3 loaded
                from botocore.config import Config

                config = Config(connect_timeout=5, read_timeout=SEND_TIMEOUT_S,
                                retries={"total_max_attempts": SEND_ATTEMPTS, "mode": "standard"})
                self._client = boto3.client("sesv2", region_name=self.region or None, config=config)
        return self._client

    def send(self, message: VerificationEmail) -> SendResult:
        kwargs: dict[str, Any] = {
            "FromEmailAddress": self.sender,
            "Destination": {"ToAddresses": [message.to]},
            "Content": {"Simple": {
                "Subject": {"Data": message.subject, "Charset": "UTF-8"},
                "Body": {"Text": {"Data": message.text, "Charset": "UTF-8"}},
            }},
        }
        if message.html:
            kwargs["Content"]["Simple"]["Body"]["Html"] = {"Data": message.html, "Charset": "UTF-8"}
        if self.configuration_set:
            kwargs["ConfigurationSetName"] = self.configuration_set
        try:
            response = self._get_client().send_email(**kwargs)
        except Exception as exc:
            # botocore ClientError carries an error code; that is all that leaves this method.
            response = getattr(exc, "response", None)
            code = response.get("Error", {}).get("Code") if isinstance(response, dict) else None
            raise EmailSendError(f"ses send failed: {code or type(exc).__name__}") from None
        logger.info("email.ses sent to_ref=%s", email_ref(message.to))
        return SendResult(provider=self.name, message_id=response.get("MessageId"))


BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


class BrevoApiEmailSender:
    """Brevo's transactional email API over HTTPS (port 443), for hosts that block SMTP ports."""

    name = "brevo"

    def __init__(self, api_key: str, sender: str, sender_name: str = "PredictiveCare",
                 post: Callable[..., Any] | None = None):
        self._api_key = api_key
        self.sender = sender
        self.sender_name = sender_name
        self._post = post

    def __repr__(self) -> str:
        return f"BrevoApiEmailSender(sender_set={bool(self.sender)}, key_set={bool(self._api_key)})"

    def payload(self, message: VerificationEmail) -> dict[str, Any]:
        body: dict[str, Any] = {
            "sender": {"name": self.sender_name, "email": self.sender},
            "to": [{"email": message.to}],
            "subject": message.subject,
            "textContent": message.text,
        }
        if message.html:
            body["htmlContent"] = message.html
        return body

    def _do_post(self, body: dict[str, Any]):
        if self._post is not None:
            return self._post(BREVO_API_URL, body, self._api_key)
        import httpx

        return httpx.post(BREVO_API_URL, json=body, timeout=SEND_TIMEOUT_S,
                          headers={"api-key": self._api_key, "accept": "application/json"})

    def send(self, message: VerificationEmail) -> SendResult:
        body = self.payload(message)
        last = "unknown"
        for attempt in range(1, SEND_ATTEMPTS + 1):
            try:
                resp = self._do_post(body)
            except Exception as exc:  # network errors: retry once
                last = type(exc).__name__
                logger.warning("email.brevo attempt=%d failed error=%s", attempt, last)
                continue
            status = getattr(resp, "status_code", 0)
            if 200 <= status < 300:
                try:
                    message_id = (resp.json() or {}).get("messageId")
                except Exception:
                    message_id = None
                logger.info("email.brevo sent to_ref=%s attempt=%d", email_ref(message.to), attempt)
                return SendResult(provider=self.name, message_id=message_id)
            last = f"HTTP {status}"
            if status < 500 and status != 429:
                break  # 4xx other than throttling: permanent (bad key, unverified sender, bad address)
            logger.warning("email.brevo attempt=%d failed error=%s", attempt, last)
        raise EmailSendError(f"brevo send failed: {last}") from None


def sender_from_env(env: Mapping[str, str] | None = None, environment: str | None = None) -> EmailSender:
    """Build the sender EMAIL_PROVIDER names. Missing settings are reported by name only.

    Unset means console, except in production: the console sender hands the verification link to whoever asked,
    so production needs EMAIL_PROVIDER set, and console only when named on purpose.
    """
    env = os.environ if env is None else env
    if environment is None:
        from app.config import get_settings
        environment = get_settings().environment
    if not (env.get("EMAIL_PROVIDER") or "").strip() and environment == "production":
        raise EmailConfigError("EMAIL_PROVIDER is not set in production; set it to brevo, smtp or ses "
                               "(console only on purpose: it returns the link to the caller)")
    provider = (env.get("EMAIL_PROVIDER") or "console").strip().lower()
    if provider == "console":
        return ConsoleEmailSender()
    if provider == "smtp":
        missing = [k for k in ("SMTP_HOST", "EMAIL_FROM") if not env.get(k)]
        if missing:
            raise EmailConfigError(f"EMAIL_PROVIDER=smtp needs {', '.join(missing)}")
        try:
            port = int(env.get("SMTP_PORT") or 587)
        except ValueError:
            raise EmailConfigError("SMTP_PORT must be a number") from None
        return SmtpEmailSender(host=env["SMTP_HOST"], port=port, sender=env["EMAIL_FROM"],
                               user=env.get("SMTP_USER", ""), password=env.get("SMTP_PASSWORD", ""))
    if provider == "ses":
        if not env.get("EMAIL_FROM"):
            raise EmailConfigError("EMAIL_PROVIDER=ses needs EMAIL_FROM")
        return SesEmailSender(sender=env["EMAIL_FROM"], region=env.get("AWS_REGION", ""),
                              configuration_set=env.get("SES_CONFIGURATION_SET", ""))
    if provider == "brevo":
        missing = [k for k in ("BREVO_API_KEY", "EMAIL_FROM") if not env.get(k)]
        if missing:
            raise EmailConfigError(f"EMAIL_PROVIDER=brevo needs {', '.join(missing)}")
        return BrevoApiEmailSender(api_key=env["BREVO_API_KEY"], sender=env["EMAIL_FROM"],
                                   sender_name=env.get("EMAIL_FROM_NAME") or "PredictiveCare")
    raise EmailConfigError("EMAIL_PROVIDER must be console, smtp, ses or brevo")
