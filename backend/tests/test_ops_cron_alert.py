"""infra/railway/ops-cron/ops.py: one alert email through Brevo on failure, none on success (HTTP mocked)."""
import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest

OPS_PY = Path(__file__).resolve().parents[2] / "infra" / "railway" / "ops-cron" / "ops.py"
KEY = "xkeysib-test-0123456789"


@pytest.fixture
def env(monkeypatch):
    values = {"API_BASE": "https://api.test", "OPS_TOKEN": "ops-token-test", "OPS_JOB": "monitor",
              "BREVO_API_KEY": KEY, "EMAIL_FROM": "sender@example.test", "RAILWAY_SERVICE_NAME": "ops-monitor",
              "RAILWAY_ENVIRONMENT_NAME": "production", "RAILWAY_PROJECT_NAME": "feisty-education"}
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("ALERT_EMAIL", raising=False)
    return monkeypatch


def load_ops(monkeypatch):
    """A fresh module (it reads API_BASE and OPS_TOKEN at import), with sleeps removed."""
    spec = importlib.util.spec_from_file_location("ops_cron", OPS_PY)
    ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ops)
    monkeypatch.setattr(ops.time, "sleep", lambda s: None)
    return ops


class Resp(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode())
        self.status = status


def fake_urlopen(api, brevo_status=201, sent=None):
    """api(req) answers the /ops calls; Brevo requests are recorded in `sent` and answered with brevo_status."""
    def urlopen(req, timeout=None):
        if req.full_url.startswith("https://api.brevo.com/"):
            sent.append(req)
            if isinstance(brevo_status, Exception):
                raise brevo_status
            if brevo_status >= 400:
                raise urllib.error.HTTPError(req.full_url, brevo_status, "err", {}, io.BytesIO(b"{}"))
            return Resp(brevo_status, {"messageId": "<m@test>"})
        return api(req)
    return urlopen


def api_down(req):
    raise urllib.error.URLError("name resolution failed")


def api_unauthorized(req):
    raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"bad token"))


def drift_ok(req):
    return Resp(200, {"status": "ok", "model_version": "v1", "n_live": 5, "features": {}, "scores": {},
                      "storage": {"status": "ok", "percent": 40}})


def test_failure_sends_one_alert_with_job_error_and_last_lines(env, capsys):
    ops = load_ops(env)
    sent = []
    env.setattr(ops.urllib.request, "urlopen", fake_urlopen(api_down, sent=sent))
    assert ops.main() == 1
    assert len(sent) == 1
    req = sent[0]
    assert req.full_url == "https://api.brevo.com/v3/smtp/email" and req.get_method() == "POST"
    assert req.get_header("Api-key") == KEY
    body = json.loads(req.data)
    assert body["to"] == [{"email": "sender@example.test"}]  # no ALERT_EMAIL: EMAIL_FROM
    assert body["sender"]["email"] == "sender@example.test"
    assert body["subject"] == "[PredictiveCare] ops-monitor failed"
    text = body["textContent"]
    assert "Job: ops-monitor (OPS_JOB=monitor), Railway feisty-education production" in text
    assert "UTC" in text
    assert "Error: GET /ops/drift failed: URLError" in text
    assert "GET /ops/drift attempt 1 failed; retrying" in text and "attempt 2 failed" in text
    assert "ops-token-test" not in text and KEY not in text
    out = capsys.readouterr()
    assert "alert sent status=201" in out.out
    for secret in (KEY, "ops-token-test", "sender@example.test"):
        assert secret not in out.out + out.err


def test_alert_email_wins_over_email_from(env):
    env.setenv("ALERT_EMAIL", "owner@example.test")
    ops = load_ops(env)
    sent = []
    env.setattr(ops.urllib.request, "urlopen", fake_urlopen(api_unauthorized, sent=sent))
    assert ops.main() == 1
    body = json.loads(sent[0].data)
    assert body["to"] == [{"email": "owner@example.test"}]
    assert "Error: GET /ops/drift returned 401: bad token" in body["textContent"]


@pytest.mark.parametrize("brevo", [401, 500, urllib.error.URLError("down"), TimeoutError()])
def test_failed_alert_send_still_exits_non_zero(env, capsys, brevo):
    ops = load_ops(env)
    sent = []
    env.setattr(ops.urllib.request, "urlopen", fake_urlopen(api_down, brevo_status=brevo, sent=sent))
    assert ops.main() == 1
    assert len(sent) == 1
    assert "alert send failed" in capsys.readouterr().out


def test_missing_brevo_settings_still_exit_non_zero_without_a_request(env, capsys):
    env.delenv("BREVO_API_KEY")
    ops = load_ops(env)
    sent = []
    env.setattr(ops.urllib.request, "urlopen", fake_urlopen(api_down, sent=sent))
    assert ops.main() == 1
    assert sent == []
    assert "alert not sent: BREVO_API_KEY or EMAIL_FROM is not set" in capsys.readouterr().out


def test_unexpected_exception_alerts_with_the_class_only(env):
    ops = load_ops(env)
    sent = []
    env.setattr(ops.urllib.request, "urlopen", fake_urlopen(lambda r: Resp(200, {"status": "ok", "features": []}),
                                                            sent=sent))
    assert ops.main() == 1  # features is a list: TypeError inside monitor()
    assert "Error: TypeError (unexpected)" in json.loads(sent[0].data)["textContent"]


def test_missing_api_settings_alert(env):
    env.delenv("OPS_TOKEN")
    ops = load_ops(env)
    sent = []
    env.setattr(ops.urllib.request, "urlopen", fake_urlopen(api_down, sent=sent))
    assert ops.main() == 1
    assert "Error: not set: OPS_TOKEN" in json.loads(sent[0].data)["textContent"]


def test_success_sends_no_email(env, capsys):
    ops = load_ops(env)
    sent = []
    env.setattr(ops.urllib.request, "urlopen", fake_urlopen(drift_ok, sent=sent))
    assert ops.main() == 0
    assert sent == []
    assert "drift status=ok" in capsys.readouterr().out
