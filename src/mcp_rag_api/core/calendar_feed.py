"""Prazos dos cartões numa agenda: um endereço iCalendar (.ics) secreto que o Google Agenda lê sozinho.

Só leitura e sem conta do Google: quem tem o endereço vê o título, o quadro, a coluna e o prazo dos cartões
abertos. O endereço aparece uma vez; gerar outro desliga o anterior.
"""

import hmac
import secrets
import uuid
from datetime import UTC, timedelta
from typing import Any

from ..config import get_settings
from ..db import audit, pool
from ..security import KBError, NotFound, Principal
from . import integrations
from .documents import parse_uuid

PROVIDER = "google-calendar"
MAX_EVENTS = 2000


async def _settings(collection_id: str | None) -> dict[str, Any]:
    cid = parse_uuid(collection_id, "collection_id") if collection_id else None
    if cid and not await pool().fetchval("SELECT 1 FROM collections WHERE id = $1", cid):
        raise KBError("Pasta não encontrada.")
    return {"collection_id": str(cid) if cid else None}


async def connect(p: Principal, collection_id: str | None = None) -> dict:
    """Cria (ou troca) o endereço. Ele volta só aqui."""
    p.require("admin")
    integrations.require_key()
    settings = await _settings(collection_id)
    token = secrets.token_urlsafe(32)
    out = await integrations.save_integration(p, PROVIDER, "Google Agenda", {"token": token}, {}, settings)
    return out | {"url": f"{get_settings().public_url.rstrip('/')}/integrations/calendar/{token}.ics"}


async def update_settings(p: Principal, integration_id: str, collection_id: str | None) -> dict:
    p.require("admin")
    row = await integrations.get_integration(p, integration_id)
    if row["provider"] != PROVIDER:
        raise KBError("Esta integração não é uma agenda.")
    settings = await _settings(collection_id)
    async with pool().acquire() as conn, conn.transaction():
        await conn.execute("UPDATE integrations SET settings = $2 WHERE id = $1", uuid.UUID(row["id"]), settings)
        await audit(conn, p.actor, "integration.settings", row["id"], provider=PROVIDER, **settings)
    return await integrations.get_integration(p, integration_id)


def _escape(text: str) -> str:
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")


def _fold(line: str) -> str:
    """O formato limita a linha a 75 bytes; a continuação começa com espaço."""
    out, size = "", 0
    for char in line:
        width = len(char.encode())
        if size + width > 75:
            out, size = out + "\r\n ", 1
        out, size = out + char, size + width
    return out


async def feed(token: str) -> str:
    """O arquivo da agenda. NotFound: endereço errado ou desligado (sem dizer qual)."""
    iid = await pool().fetchval("SELECT id FROM integrations WHERE provider = $1 AND disabled_at IS NULL", PROVIDER)
    if iid is None:
        raise NotFound("Agenda não encontrada.")
    creds, info = await integrations.credentials_of(iid)
    if not hmac.compare_digest(str(creds.get("token") or "").encode(), token.encode()):
        raise NotFound("Agenda não encontrada.")
    rows = await pool().fetch(
        "SELECT c.id, c.title, c.due_date, c.updated_at, k.name AS column_name, b.name AS board "
        "FROM cards c JOIN board_columns k ON k.id = c.column_id JOIN boards b ON b.id = c.board_id "
        "WHERE c.due_date IS NOT NULL AND c.archived_at IS NULL AND b.archived_at IS NULL "
        "AND k.role IS DISTINCT FROM 'done' AND ($1::uuid IS NULL OR b.collection_id = $1) "
        "ORDER BY c.due_date DESC, c.id LIMIT $2",
        uuid.UUID(info["settings"]["collection_id"]) if (info.get("settings") or {}).get("collection_id") else None,
        MAX_EVENTS,
    )
    await pool().execute(
        "UPDATE integrations SET last_ok_at = now(), last_error = NULL, "
        "account = account || jsonb_build_object('read_at', now()) WHERE id = $1",
        iid,
    )
    link = f"{get_settings().public_url.rstrip('/')}/dashboard"
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Concilium//Prazos//PT", "X-WR-CALNAME:Concilium"]
    for r in rows:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{r['id']}@concilium",
            f"DTSTAMP:{r['updated_at'].astimezone(UTC):%Y%m%dT%H%M%SZ}",
            f"DTSTART;VALUE=DATE:{r['due_date']:%Y%m%d}",
            f"DTEND;VALUE=DATE:{r['due_date'] + timedelta(days=1):%Y%m%d}",
            f"SUMMARY:{_escape(r['title'])}",
            f"DESCRIPTION:{_escape(r['board'])} · {_escape(r['column_name'])}\\n{link}",
            "TRANSP:TRANSPARENT",
            "END:VEVENT",
        ]
    return "\r\n".join(_fold(line) for line in [*lines, "END:VCALENDAR"]) + "\r\n"
