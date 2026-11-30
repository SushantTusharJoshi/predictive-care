"""A login must not block the event loop (docs/load/load-stress-2026-11-28.md).

bcrypt takes about 0.2 s of CPU per check. Run inline in the async route, each login stalled every request in flight;
under load with 4% logins the API served half the throughput. The route now runs authenticate in a worker thread.
"""
import asyncio
import time
from unittest.mock import patch

import httpx

SLOW = 0.6


def on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def slow_authenticate(calls: list):
    def authenticate(username: str, password: str):
        calls.append(on_event_loop())
        time.sleep(SLOW)  # stands in for bcrypt: blocking, CPU or I/O
        return {"username": username, "role": "admin", "name": "Admin", "demo": False}
    return authenticate


def test_login_runs_authenticate_off_the_event_loop(client):
    calls: list[bool] = []
    with patch("app.main.authenticate", slow_authenticate(calls)):
        resp = client.post("/auth/login", json={"username": "real.admin", "password": "admin"})
    assert resp.status_code == 200
    assert calls == [False], "authenticate ran on the event loop thread"


def test_other_requests_are_served_while_a_login_is_checking_its_password(client):
    from app.main import app

    calls: list[bool] = []

    async def scenario() -> tuple[float, float]:
        transport = httpx.ASGITransport(app=app, client=("10.9.9.9", 1234))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            t0 = time.monotonic()

            async def login() -> float:
                r = await ac.post("/auth/login", json={"username": "real.admin", "password": "x"})
                assert r.status_code == 200
                return time.monotonic() - t0

            async def health() -> float:
                await asyncio.sleep(0.05)  # the login is inside authenticate by now
                r = await ac.get("/health")
                assert r.status_code == 200
                return time.monotonic() - t0

            login_done, health_done = await asyncio.gather(login(), health())
            return health_done, login_done

    with patch("app.main.authenticate", slow_authenticate(calls)):
        health_done, login_done = asyncio.run(scenario())
    assert login_done >= SLOW
    # blocked, /health would finish only after the login's password check
    assert health_done < SLOW / 2, f"/health finished {health_done:.2f} s in, behind a login"
