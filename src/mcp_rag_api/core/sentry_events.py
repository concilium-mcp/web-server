"""Sentry nos quadros: cada erro novo vira um cartão, por webhook de uma integração interna.

Só recebe: o Sentry assina o corpo com o Client Secret (HMAC-SHA256), e é só ele que guardamos. O texto do erro
vem de fora e entra no cartão como dado. Um defeito que gera centenas de erros não pode encher o quadro: há um
limite por hora.
"""

import asyncio
import hashlib
import hmac
import json
import logging
import re
import uuid
from typing import Any

from ..db import audit, pool
from ..security import KBError, NotFound, PermissionDenied, Principal
from . import boards, integrations
from .documents import parse_uuid

logger = logging.getLogger(__name__)

PROVIDER = "sentry"
MAX_PER_HOUR = 50
# o Sentry reenvia quando demoramos: um aviso por vez evita dois cartões para o mesmo erro
_lock = asyncio.Lock()


async def _settings(board_id: str, follow: bool) -> dict[str, Any]:
    bid = parse_uuid(board_id, "board_id")
    if not await pool().fetchval("SELECT 1 FROM boards WHERE id = $1 AND archived_at IS NULL", bid):
        raise KBError("Escolha o quadro que vai receber os erros.")
    return {"board_id": str(bid), "follow": follow}


async def connect(p: Principal, secret: str, board_id: str, follow: bool = True) -> dict:
    p.require("admin")
    integrations.require_key()
    secret = secret.strip()
    if not re.fullmatch(r"[!-~]{16,200}", secret):
        raise KBError("Cole o Client Secret completo, sem espaços.")
    settings = await _settings(board_id, follow)
    return await integrations.save_integration(p, PROVIDER, "Sentry", {"secret": secret}, {}, settings)


async def update_settings(p: Principal, integration_id: str, board_id: str, follow: bool) -> dict:
    p.require("admin")
    row = await integrations.get_integration(p, integration_id)
    if row["provider"] != PROVIDER:
        raise KBError("Esta integração não recebe erros do Sentry.")
    settings = await _settings(board_id, follow)
    async with pool().acquire() as conn, conn.transaction():
        await conn.execute("UPDATE integrations SET settings = $2 WHERE id = $1", uuid.UUID(row["id"]), settings)
        await audit(conn, p.actor, "integration.settings", row["id"], provider=PROVIDER, **settings)
    return await integrations.get_integration(p, integration_id)


def _line(value: Any, limit: int = 200) -> str:
    return " ".join(str(value or "").split())[:limit]


def _describe(issue: dict) -> str:
    facts = [
        f"Sentry {_line(issue.get('shortId'), 60)}".strip(),
        *(
            f"{name}: {_line(value, 80)}"
            for name, value in (
                ("Projeto", (issue.get("project") or {}).get("name")),
                ("Nível", issue.get("level")),
                ("Prioridade", issue.get("priority")),
            )
            if value
        ),
    ]
    culprit = _line(issue.get("culprit"), 300)
    url = str(issue.get("web_url") or issue.get("permalink") or "")
    safe = url if url.startswith("https://") and len(url) <= 500 and not re.search(r"\s", url) else ""
    return "\n".join(filter(None, [" · ".join(facts), f"Onde: {culprit}" if culprit else "", safe]))


async def _card_of(iid: uuid.UUID, issue_id: str) -> Any:
    return await pool().fetchrow(
        "SELECT c.id, c.archived_at, b.archived_at AS board_archived_at, k.role "
        "FROM external_refs r JOIN cards c ON c.id::text = r.local_id "
        "JOIN board_columns k ON k.id = c.column_id JOIN boards b ON b.id = c.board_id "
        "WHERE r.integration_id = $1 AND r.kind = 'card' AND r.external_id = $2",
        iid,
        issue_id,
    )


async def _created(p: Principal, iid: uuid.UUID, issue: dict, settings: dict, origin: boards.Origin) -> str:
    recent = await pool().fetchval(
        "SELECT count(*) FROM external_refs WHERE integration_id = $1 AND kind = 'card' "
        "AND updated_at > now() - interval '1 hour'",
        iid,
    )
    if recent >= MAX_PER_HOUR:
        raise KBError(f"Passou de {MAX_PER_HOUR} erros novos em uma hora: os seguintes não viraram cartão.")
    card = await boards.create_card(
        p,
        settings["board_id"],
        _line(issue.get("title"), boards.CARD_TITLE_MAX) or "Erro sem título",
        _describe(issue),
        labels=["sentry"],
        origin=origin,
    )
    # o cartão pode ter sido apagado de vez: a referência antiga dá lugar à nova
    await pool().execute(
        "INSERT INTO external_refs (integration_id, kind, local_id, external_id) VALUES ($1, 'card', $2, $3) "
        "ON CONFLICT (integration_id, kind, external_id) DO UPDATE SET local_id = excluded.local_id, "
        "updated_at = now()",
        iid,
        str(card["id"]),
        str(issue["id"]),
    )
    return "created"


async def _follow(p: Principal, card: Any, action: str, settings: dict, origin: boards.Origin) -> str:
    if card["archived_at"] or card["board_archived_at"]:
        return "ignored"
    card_id, move = str(card["id"]), settings.get("follow")
    if action == "resolved":
        text = "Resolvido no Sentry."
        if move and card["role"] != "done":
            try:
                await boards.finish_card(p, card_id, text, origin=origin)
                return "finished"
            except KBError as e:  # ex.: quadro sem coluna de feito
                logger.info("sentry: cartão %s não concluído: %s", card_id, e)
    else:
        text = "O erro voltou a aparecer no Sentry."
        if move and card["role"] == "done":
            for role in ("ready", "backlog"):
                try:
                    await boards.update_card(p, card_id, column=role, origin=origin)
                    break
                except KBError:
                    continue
    await boards.log_card(p, card_id, text, origin=origin)
    return "logged"


async def handle(body: bytes, headers: Any) -> dict:
    """Confere a assinatura e aplica. PermissionDenied: segredo errado; NotFound: não conectado."""
    iid = await pool().fetchval("SELECT id FROM integrations WHERE provider = $1 AND disabled_at IS NULL", PROVIDER)
    if iid is None:
        raise NotFound("Sentry não está conectado.")
    creds, info = await integrations.credentials_of(iid)
    expected = hmac.new(str(creds["secret"]).encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest((headers.get("sentry-hook-signature") or "").encode(), expected.encode()):
        raise PermissionDenied("Assinatura do Sentry inválida.")
    try:
        data = json.loads(body)
        action, resource = str(data.get("action")), headers.get("sentry-hook-resource")
        issue = (data.get("data") or {}).get("issue") or {}
        issue_id = str(issue.get("id") or "")[:100]
    except (ValueError, AttributeError):
        raise KBError("Corpo do webhook inválido.") from None
    p = Principal(actor=f"integration:{PROVIDER}", scopes=frozenset({"write"}))
    origin, settings = boards.Origin.of(p.actor, None), info.get("settings") or {}
    result, error = "ignored", None
    if resource == "issue" and issue_id:
        async with _lock:
            card = await _card_of(iid, issue_id)
            try:
                if card is None and action == "created":
                    result = await _created(p, iid, issue, settings, origin)
                elif card is not None and action in ("resolved", "unresolved"):
                    result = await _follow(p, card, action, settings, origin)
            except KBError as e:  # aparece no painel; pedir reenvio ao Sentry não resolveria
                logger.warning("sentry: aviso não aplicado: %s", e)
                result, error = "failed", str(e)
    await integrations.mark(iid, error)
    await pool().execute(
        "UPDATE integrations SET account = account || jsonb_build_object('received_at', now()) WHERE id = $1", iid
    )
    return {"result": result}
