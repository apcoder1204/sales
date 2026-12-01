"""WhatsApp sender management: see the linked sender, reconnect it, link a
new sender number with a pairing code (superadmin only), and the watchdog
that reconnects a dropped session by itself. Never available on demo, which
shares the gateway with prod."""
import json

import httpx
import pytest
from sqlalchemy import select

from app.config import settings
from app.main import app as fastapi_app
from app.models.audit_log import AuditLog
from app.services import whatsapp_sender_service as sender_service
from app.services.whatsapp_gateway import WhatsAppGateway, get_whatsapp_gateway
from tests.conftest import auth_headers, make_user


class FakeGateway:
    """Behaves like an OpenWA session: logout wipes the link, start brings a
    linked session to ready and an unlinked one to qr_ready."""

    def __init__(self, status="ready", phone="255656653665"):
        self.status, self.phone, self.calls = status, phone, []

    async def session_status(self) -> str:
        return self.status

    async def session_info(self):
        return {"status": self.status, "phone": self.phone, "pushName": "Duka",
                "connectedAt": "2026-12-01T21:19:38.045Z"}

    async def start_session(self) -> bool:
        self.calls.append("start")
        self.status = "ready" if self.phone else "qr_ready"
        return True

    async def logout_session(self) -> None:
        self.calls.append("logout")
        self.status, self.phone = "disconnected", None

    async def request_pairing_code(self, phone: str) -> str:
        self.calls.append(f"pair:{phone}")
        return "ABCD1234"


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(settings, "WHATSAPP_ENABLED", True)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    gw = FakeGateway()
    fastapi_app.dependency_overrides[get_whatsapp_gateway] = lambda: gw
    yield gw
    fastapi_app.dependency_overrides.pop(get_whatsapp_gateway, None)


# ── Gateway client ──────────────────────────────────────────────────────────

def _gateway(handler) -> WhatsAppGateway:
    return WhatsAppGateway(base_url="http://openwa.test/api", api_key="k", session_id="S1",
                           timeout=5, transport=httpx.MockTransport(handler))


async def test_gateway_start_logout_and_pairing_calls():
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path, json.loads(request.content) if request.content else None))
        if request.url.path.endswith("/pairing-code"):
            return httpx.Response(201, json={"pairingCode": "WXYZ9876", "status": "qr_ready"})
        return httpx.Response(200, json={"id": "S1", "status": "initializing"})

    gw = _gateway(handler)
    assert await gw.start_session() is True
    await gw.logout_session()
    assert await gw.request_pairing_code("255712345678") == "WXYZ9876"
    assert seen == [
        ("POST", "/api/sessions/S1/start", None),
        ("POST", "/api/sessions/S1/logout", None),
        ("POST", "/api/sessions/S1/pairing-code", {"phoneNumber": "255712345678"}),
    ]


async def test_gateway_session_info_never_raises():
    def handler(request):
        raise httpx.ConnectError("down")
    assert await _gateway(handler).session_info() is None


# ── API ─────────────────────────────────────────────────────────────────────

async def test_sender_info_for_admins_only(client, db_session, fake):
    for role in ("super_admin", "admin"):
        r = await client.get("/api/v1/whatsapp/sender", headers=auth_headers(await make_user(db_session, role)))
        assert r.status_code == 200, r.text
        assert r.json()["phone"] == "255656653665" and r.json()["status"] == "ready"
    assert r.json()["can_change"] is False  # the admin sees it but cannot change it
    cashier = await make_user(db_session, "cashier")
    assert (await client.get("/api/v1/whatsapp/sender", headers=auth_headers(cashier))).status_code == 403


async def test_superadmin_links_new_sender(client, db_session, fake):
    boss = await make_user(db_session, "super_admin")
    r = await client.post("/api/v1/whatsapp/sender/link", json={"number": "0712 345 678"}, headers=auth_headers(boss))
    assert r.status_code == 200, r.text
    assert r.json() == {"pairing_code": "ABCD1234", "phone": "255712345678"}
    assert fake.calls == ["logout", "start", "pair:255712345678"]
    audit = (await db_session.execute(select(AuditLog).where(
        AuditLog.action == "WHATSAPP_SENDER_LINK", AuditLog.user_id == boss.id))).scalars().all()
    assert [(a.details["old_phone"], a.details["new_phone"]) for a in audit] == [("255656653665", "255712345678")]


async def test_new_code_while_waiting_skips_logout(client, db_session, fake):
    fake.status, fake.phone = "qr_ready", None
    boss = await make_user(db_session, "super_admin")
    r = await client.post("/api/v1/whatsapp/sender/link", json={"number": "255712345678"}, headers=auth_headers(boss))
    assert r.status_code == 200, r.text
    assert fake.calls == ["pair:255712345678"]


async def test_only_superadmin_links(client, db_session, fake):
    admin = await make_user(db_session, "admin")
    r = await client.post("/api/v1/whatsapp/sender/link", json={"number": "0712345678"}, headers=auth_headers(admin))
    assert r.status_code == 403
    assert fake.calls == []


async def test_bad_sender_number_rejected(client, db_session, fake):
    boss = await make_user(db_session, "super_admin")
    r = await client.post("/api/v1/whatsapp/sender/link", json={"number": "0712"}, headers=auth_headers(boss))
    assert r.status_code == 400 and fake.calls == []


async def test_sender_locked_on_demo(client, db_session, fake, monkeypatch):
    monkeypatch.setattr(settings, "ENVIRONMENT", "demo")
    boss = await make_user(db_session, "super_admin")
    for method, path, body in (("post", "/api/v1/whatsapp/sender/link", {"number": "0712345678"}),
                               ("post", "/api/v1/whatsapp/sender/reconnect", None)):
        r = await getattr(client, method)(path, json=body, headers=auth_headers(boss))
        assert r.status_code == 403 and r.json()["code"] == "WHATSAPP_SENDER_LOCKED", r.text
    r = await client.get("/api/v1/whatsapp/sender", headers=auth_headers(boss))
    assert r.json()["can_change"] is False and r.json()["can_reconnect"] is False
    assert fake.calls == []


async def test_reconnect_starts_dropped_session(client, db_session, fake):
    fake.status = "disconnected"
    admin = await make_user(db_session, "admin")
    r = await client.post("/api/v1/whatsapp/sender/reconnect", headers=auth_headers(admin))
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ready" and fake.calls == ["start"]


# ── Watchdog ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status, restarted", [
    ("disconnected", True), ("failed", True),
    ("ready", False), ("initializing", False), ("qr_ready", False), ("unreachable", False),
])
async def test_watchdog_restarts_only_dropped_sessions(db_session, fake, status, restarted):
    fake.status = status
    assert await sender_service.watchdog_tick(db_session, fake) is restarted
    assert fake.calls == (["start"] if restarted else [])


async def test_watchdog_never_runs_on_demo_or_when_disabled(db_session, fake, monkeypatch):
    fake.status = "disconnected"
    monkeypatch.setattr(settings, "ENVIRONMENT", "demo")
    assert await sender_service.watchdog_tick(db_session, fake) is False
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "WHATSAPP_ENABLED", False)
    assert await sender_service.watchdog_tick(db_session, fake) is False
    assert fake.calls == []
