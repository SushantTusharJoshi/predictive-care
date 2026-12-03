"""infra/railway/ops-cron/ops.py OPS_JOB=notify: reminders, then the care-team alert sweep (HTTP mocked)."""
import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest

OPS_PY = Path(__file__).resolve().parents[2] / "infra" / "railway" / "ops-cron" / "ops.py"


@pytest.fixture
def env(monkeypatch):
    values = {"API_BASE": "https://api.test", "OPS_TOKEN": "ops-token-test", "OPS_JOB": "notify",
              "BREVO_API_KEY": "xkeysib-test-0123456789", "EMAIL_FROM": "sender@example.test",
              "RAILWAY_SERVICE_NAME": "ops-notify", "RAILWAY_ENVIRONMENT_NAME": "production"}
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("ALERT_EMAIL", raising=False)
    return monkeypatch


def load_ops(monkeypatch):
    spec = importlib.util.spec_from_file_location("ops_cron_notify", OPS_PY)
    ops = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ops)
    monkeypatch.setattr(ops.time, "sleep", lambda s: None)
    return ops


class Resp(io.BytesIO):
    def __init__(self, status, body):
        super().__init__(json.dumps(body).encode())
        self.status = status


def fake_urlopen(api, sent):
    """api(req) answers the /ops calls; Brevo requests are recorded in `sent` and accepted."""
    def urlopen(req, timeout=None):
        if req.full_url.startswith("https://api.brevo.com/"):
            sent.append(req)
            return Resp(201, {"messageId": "<m@test>"})
        return api(req)
    return urlopen

NOTIFY_OK = {"sent": 2, "already_sent": 0, "skipped_reserved": 0, "skipped_preference": 0, "failed": 0,
             "sent_today": 2, "cap": 300, "cap_reached": False}
ALERTS_OK = {"assessed": 10, "levels": {"low": 9, "high": 1}, "level_changes": 1, "first_seen": 0,
             "outreach_recorded_silently": 0, "created": 1, "by_kind": {"level_up:high": 1}, "model_version": "v1"}


def api(notify=(200, NOTIFY_OK), alerts=(200, ALERTS_OK), calls=None):
    def answer(req):
        path = req.full_url.removeprefix("https://api.test")
        if calls is not None:
            calls.append((req.get_method(), path))
        status, body = {"/ops/notify": notify, "/ops/alerts/evaluate": alerts}[path]
        if isinstance(status, Exception):
            raise status
        if status >= 400:
            raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(json.dumps(body).encode()))
        return Resp(status, body)
    return answer


def run(env, sent, **kw):
    ops = load_ops(env)
    env.setattr(ops.urllib.request, "urlopen", fake_urlopen(api(**kw), sent=sent))
    return ops.main()


def test_notify_runs_reminders_then_the_alert_sweep(env, capsys):
    calls, sent = [], []
    assert run(env, sent, calls=calls) == 0
    assert calls == [("POST", "/ops/notify"), ("POST", "/ops/alerts/evaluate")]
    out = capsys.readouterr().out
    assert "notify sent=2" in out
    assert 'alerts assessed=10 level_changes=1 first_seen=0 created=1 by_kind={"level_up:high": 1}' in out
    assert sent == []


def test_models_not_loaded_is_a_skip_not_a_failure(env, capsys):
    sent = []
    assert run(env, sent, alerts=(503, {"detail": "Models not loaded"})) == 0
    assert "alerts skipped: models not loaded" in capsys.readouterr().out
    assert sent == []


def test_other_alert_errors_fail_the_job_with_one_email(env, capsys):
    sent = []
    assert run(env, sent, alerts=(500, {"detail": "boom"})) == 1
    assert len(sent) == 1
    text = json.loads(sent[0].data)["textContent"]
    assert "/ops/alerts/evaluate returned 500" in text
    assert "notify sent=2" in text  # the reminders still went out and are in the last lines


def test_a_reminder_failure_still_runs_the_sweep(env, capsys):
    calls, sent = [], []
    assert run(env, sent, notify=(401, {"detail": "bad token"}), calls=calls) == 1
    assert ("POST", "/ops/alerts/evaluate") in calls
    assert "alerts assessed=10" in capsys.readouterr().out
    assert len(sent) == 1
    assert "/ops/notify returned 401" in json.loads(sent[0].data)["textContent"]


def test_both_failing_reports_both(env):
    sent = []
    assert run(env, sent, notify=(401, {"detail": "x"}), alerts=(500, {"detail": "boom"})) == 1
    text = json.loads(sent[0].data)["textContent"]
    assert "/ops/notify returned 401" in text and "/ops/alerts/evaluate returned 500" in text


def test_models_not_loaded_is_not_retried(env):
    calls = []
    assert run(env, [], alerts=(503, {"detail": "Models not loaded"}), calls=calls) == 0
    assert calls.count(("POST", "/ops/alerts/evaluate")) == 1


def test_rate_limited_sweep_is_a_skip(env, capsys):
    sent = []
    assert run(env, sent, alerts=(429, {"detail": "slow down"})) == 0
    assert "alerts skipped: rate limited" in capsys.readouterr().out
    assert sent == []


def test_an_unexpected_reminder_error_still_runs_the_sweep(env, capsys):
    import http.client
    calls, sent = [], []
    assert run(env, sent, notify=(http.client.RemoteDisconnected("closed"), None), calls=calls) == 1
    assert ("POST", "/ops/alerts/evaluate") in calls
    assert "alerts assessed=10" in capsys.readouterr().out
    assert "reminders: RemoteDisconnected (unexpected)" in json.loads(sent[0].data)["textContent"]


def test_the_ops_token_is_never_printed(env, capsys):
    run(env, [], alerts=(500, {"detail": "boom"}))
    out = capsys.readouterr()
    assert "ops-token-test" not in out.out + out.err


def test_a_proxy_503_is_retried_once(env):
    calls = []
    assert run(env, [], alerts=(503, {"detail": "Application failed to respond"}), calls=calls) == 1
    assert calls.count(("POST", "/ops/alerts/evaluate")) == 2
