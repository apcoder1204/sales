"""The WhatsApp sender: the phone the OpenWA gateway is linked to.

- See it and reconnect it (admin and superadmin).
- Link a different phone with a pairing code (superadmin only).
- A watchdog reconnects a dropped session by itself (server reboot, gateway
  restart), so reports keep going without anyone touching the server.

Never available on demo: demo shares the gateway with prod, and a demo
visitor must not be able to touch the real sender.
"""
import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import whatsapp_error
from app.core.phone import normalize_phone
from app.services.audit_service import audit_service
from app.services.whatsapp_gateway import GatewayError

logger = logging.getLogger("dukani.whatsapp")

# Statuses a plain start fixes. qr_ready (waiting for a phone to be linked)
# and initializing are left alone: restarting them would cut a link short.
RESTARTABLE = frozenset({"disconnected", "failed"})
WAIT_SECONDS = 25.0
POLL_SECONDS = 1.0
_WATCHDOG_LOCK = text("SELECT pg_try_advisory_xact_lock(hashtext('dukani_whatsapp_watchdog'))")


def manageable() -> bool:
    return settings.WHATSAPP_ENABLED and settings.ENVIRONMENT != "demo"


async def _wait_for(gateway, wanted: set[str]) -> str:
    """Poll the session until its status is one of `wanted` or time runs out."""
    waited, status = 0.0, await gateway.session_status()
    while status not in wanted and waited < WAIT_SECONDS:
        await asyncio.sleep(POLL_SECONDS)
        waited += POLL_SECONDS
        status = await gateway.session_status()
    return status


async def sender_info(gateway, user) -> dict:
    info = await gateway.session_info() or {}
    ok = manageable()
    return {
        "status": str(info.get("status") or "unreachable"),
        "phone": info.get("phone"),
        "name": info.get("pushName"),
        "connected_at": info.get("connectedAt"),
        "can_reconnect": ok,
        "can_change": ok and user.role.name == "super_admin",
    }


async def _audit(db: AsyncSession, user, action: str, details: dict) -> None:
    await audit_service.log(
        db, action=action, category="system", user_id=user.id, username=user.username,
        user_role=user.role.name, entity_type="whatsapp_sender", entity_id=settings.OPENWA_SESSION_ID or "",
        details=details,
    )


async def reconnect(db: AsyncSession, gateway, user) -> dict:
    if not manageable():
        raise whatsapp_error("WHATSAPP_SENDER_LOCKED")
    status = await gateway.session_status()
    if status != "ready":
        try:
            await gateway.start_session()
        except GatewayError as e:
            raise whatsapp_error("WHATSAPP_GATEWAY_ERROR") from e
        status = await _wait_for(gateway, {"ready", "qr_ready"})
    await _audit(db, user, "WHATSAPP_SENDER_RECONNECT", {"status": status})
    return await sender_info(gateway, user)


async def link(db: AsyncSession, gateway, raw_number: str, user) -> dict:
    """Unlink the current phone (if any) and return a pairing code for the
    new one. The code is entered on the new phone: WhatsApp → Linked
    devices → Link a device → Link with phone number instead."""
    if not manageable():
        raise whatsapp_error("WHATSAPP_SENDER_LOCKED")
    phone = normalize_phone(raw_number)
    info = await gateway.session_info()
    if info is None:
        raise whatsapp_error("WHATSAPP_GATEWAY_ERROR")
    old_phone, status = info.get("phone"), info.get("status")
    try:
        if status != "qr_ready":  # already waiting for a phone: just a new code
            if old_phone or status == "ready":
                await gateway.logout_session()
            await gateway.start_session()
            if await _wait_for(gateway, {"qr_ready"}) != "qr_ready":
                raise whatsapp_error("WHATSAPP_PAIRING_NOT_READY")
        code = await gateway.request_pairing_code(phone)
    except GatewayError as e:
        raise whatsapp_error("WHATSAPP_GATEWAY_ERROR") from e
    await _audit(db, user, "WHATSAPP_SENDER_LINK", {"old_phone": old_phone, "new_phone": phone})
    return {"pairing_code": code, "phone": phone}


async def watchdog_tick(db: AsyncSession, gateway) -> bool:
    """Reconnect the session if it has dropped. One worker at a time (the
    advisory lock is held until the caller ends its transaction). True if a
    restart was started."""
    if not manageable():
        return False
    if not (await db.execute(_WATCHDOG_LOCK)).scalar():
        return False
    status = await gateway.session_status()
    if status not in RESTARTABLE:
        return False
    try:
        started = await gateway.start_session()
    except GatewayError as e:
        logger.warning("WhatsApp watchdog: restart failed: %s", e)
        return False
    logger.warning("WhatsApp watchdog: session was %s, restart %s", status, "started" if started else "refused")
    return started


async def watchdog_loop() -> None:
    from app.db.session import AsyncSessionLocal
    from app.services.whatsapp_gateway import get_whatsapp_gateway

    gateway = get_whatsapp_gateway()
    interval = settings.WHATSAPP_WATCHDOG_SECONDS
    await asyncio.sleep(min(30, interval))  # soon after boot: the reboot case
    while True:
        try:
            async with AsyncSessionLocal() as db:
                await watchdog_tick(db, gateway)
                await db.rollback()  # ends the transaction, releasing the lock
        except Exception:  # never let the loop die
            logger.exception("WhatsApp watchdog tick failed")
        await asyncio.sleep(interval)
