"""Avisos de saída: quando um cartão ou nota muda, avisa um webhook ou um canal de conversa.

Webhook (e n8n, Make, Zapier, que recebem o mesmo formato): um POST JSON por aviso, assinado com
HMAC-SHA256 no header X-Concilium-Signature. Slack, Discord, Teams, Telegram e e-mail: uma mensagem de texto, com
os avisos acumulados juntos (importar 200 notas não vira 200 mensagens).

Sai só título, nomes (quadro, coluna, pasta) e quem mudou; nunca o conteúdo da nota ou do cartão. A URL do
webhook e o token são segredos: ficam cifrados (core/integrations.py) e não aparecem em erro nem em log.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import secrets
import socket
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import asyncpg
import httpx

from ..config import get_settings
from ..db import audit, pool
from ..security import KBError, Principal
from . import integrations, mailer
from .documents import parse_uuid

logger = logging.getLogger(__name__)

EVENTS = ("card.created", "card.moved", "card.review", "card.done", "card.blocked", "note.created", "note.updated")
WEBHOOK_PROVIDERS = ("webhook", "n8n", "make", "zapier")
CHAT_PROVIDERS = ("slack", "discord", "teams", "telegram", "email")
PROVIDERS = WEBHOOK_PROVIDERS + CHAT_PROVIDERS
NAMES = {
    "webhook": "Webhook",
    "n8n": "n8n",
    "make": "Make",
    "zapier": "Zapier",
    "slack": "Slack",
    "discord": "Discord",
    "teams": "Microsoft Teams",
    "telegram": "Telegram",
    "email": "E-mail",
}
# host de cada serviço: evita colar a URL no cartão errado (".x" = qualquer subdomínio de x)
HOSTS = {
    "make": (".make.com",),
    "zapier": ("hooks.zapier.com",),
    "slack": ("hooks.slack.com",),
    "discord": ("discord.com", "discordapp.com"),
    "teams": (".webhook.office.com", ".logic.azure.com", ".api.powerplatform.com"),
}
TELEGRAM_TOKEN_RE = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{20,}$")
TELEGRAM_CHAT_RE = re.compile(r"^(-?\d+|@\w{4,})$")

MAX_ATTEMPTS = 6
BATCH = 50
CHAT_LINES = 10
TIMEOUT = 10
KEEP_DAYS = 7

# troca só em teste
_transport: httpx.AsyncBaseTransport | None = None


# ---------------------------------------------------------------- destino


async def _resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


async def _public_ip(host: str, port: int) -> str | None:
    """IP a usar na conexão, ou None quando a rede interna está liberada. O servidor faz o POST: sem esta
    trava, a URL alcançaria serviços internos (banco, metadados da nuvem). Conectar no IP conferido evita
    que o DNS responda outra coisa entre a conferência e o envio."""
    if get_settings().outgoing_allow_private:
        return None
    try:
        ips = await _resolve(host, port)
    except OSError:
        raise KBError(f"Não encontrei o endereço {host}.") from None
    if not ips or any(not _is_public(ip) for ip in ips):
        raise KBError(
            f"{host} aponta para uma rede interna. Para permitir (ex.: n8n no mesmo servidor), "
            "defina OUTGOING_ALLOW_PRIVATE=true no servidor."
        )
    return ips[0]


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(addr, ipaddress.IPv6Address):
        inner = addr.ipv4_mapped or addr.sixtofour
        if inner is not None:
            return inner.is_global and not inner.is_multicast
        if addr in ipaddress.ip_network("64:ff9b::/96"):  # NAT64: leva a um IPv4 qualquer
            return False
    return addr.is_global and not addr.is_multicast


def _check_url(provider: str, url: str) -> str:
    """Confere o formato da URL e devolve o host (a parte que pode aparecer na tela)."""
    try:
        parts = urlsplit(url)
        host, _ = (parts.hostname or "").lower(), parts.port
    except ValueError:
        raise KBError("URL inválida.") from None
    if not host or parts.username or parts.password:
        raise KBError("URL inválida.")
    if parts.scheme != "https" and not (parts.scheme == "http" and get_settings().outgoing_allow_private):
        raise KBError("A URL precisa começar com https://.")
    allowed = HOSTS.get(provider)
    if allowed and not any(host.endswith(h) if h.startswith(".") else host == h for h in allowed):
        raise KBError(f"Esta não parece uma URL do {NAMES[provider]}.")
    return host


async def _post(url: str, body: bytes, headers: dict[str, str] | None = None) -> None:
    """POST sem seguir redirecionamento. O erro traz só o status: a URL é segredo."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    target = httpx.URL(url)
    ip = await _public_ip(host, parts.port or (443 if parts.scheme == "https" else 80))
    extensions: dict[str, Any] = {}
    all_headers = {"Content-Type": "application/json", "User-Agent": "Concilium", **(headers or {})}
    if ip:
        all_headers["Host"] = parts.netloc
        extensions["sni_hostname"] = host  # o certificado continua conferido contra o nome, não contra o IP
        target = target.copy_with(host=ip)
    try:
        async with (
            httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, trust_env=False, transport=_transport) as http,
            http.stream("POST", target, content=body, headers=all_headers, extensions=extensions) as r,
        ):
            status = r.status_code
    except httpx.TimeoutException:
        raise KBError("O destino não respondeu a tempo.") from None
    except httpx.HTTPError:
        raise KBError("Não consegui conectar ao destino.") from None
    if status >= 300:
        raise KBError(f"O destino recusou o aviso (HTTP {status}).")


# ---------------------------------------------------------------- formato


def _link(event: str, target_id: str) -> str:
    base = f"{get_settings().public_url.rstrip('/')}/dashboard"
    return f"{base}#/notes/{target_id}" if event.startswith("note.") else base


def _who(actor: str) -> str:
    return actor.split(":", 1)[-1]


def _line(row: dict[str, Any]) -> str:
    d = row["data"]
    title, who = f"“{d.get('title')}”", _who(row["actor"])
    where = f" ({d['board']})" if d.get("board") else f" ({d['collection']})" if d.get("collection") else ""
    return {
        "card.created": f"Cartão criado: {title}{where}, por {who}",
        "card.moved": f"Cartão {title}{where} foi para {d.get('column')}, por {who}",
        "card.review": f"Aguardando revisão: {title}{where}, por {who}",
        "card.done": f"Cartão concluído: {title}{where}, por {who}",
        "card.blocked": f"Cartão bloqueado: {title}{where}, por {who}. Motivo: {d.get('reason')}",
        "note.created": f"Nota criada: {title}{where}, por {who}",
        "note.updated": f"Nota atualizada: {title}{where}, por {who}",
    }.get(row["event"], "Teste do Concilium: a conexão está funcionando.")


def _message(rows: list[dict[str, Any]]) -> str:
    lines = [_line(r)[:300] for r in rows[:CHAT_LINES]]
    if len(rows) > CHAT_LINES:
        lines.append(f"… e mais {len(rows) - CHAT_LINES}")
    if rows[0]["event"] != "ping":
        lines.append(_link(rows[0]["event"], rows[0]["target_id"]) if len(rows) == 1 else _link("", ""))
    return "\n".join(lines)


def _chat_body(provider: str, text: str, creds: dict[str, Any]) -> dict[str, Any]:
    """Texto vem de pessoas e agentes: cada formato neutraliza menções (@everyone) e marcação."""
    if provider == "slack":
        safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return {"text": safe, "unfurl_links": False}
    if provider == "discord":
        return {"content": text[:2000], "allowed_mentions": {"parse": []}}
    if provider == "telegram":
        return {"chat_id": creds["chat_id"], "text": text[:4096], "link_preview_options": {"is_disabled": True}}
    blocks = [
        {"type": "TextBlock", "text": re.sub(r"([\\*_\[\]()~`#])", r"\\\1", ln), "wrap": True}
        for ln in text.split("\n")
    ]
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4"}
    attachment = {"contentType": "application/vnd.microsoft.card.adaptive", "content": {**card, "body": blocks}}
    return {"type": "message", "attachments": [attachment]}


def signature(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _send(provider: str, creds: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """Um envio: o aviso (webhook, rows tem um só) ou a mensagem com os acumulados (canais)."""
    if provider == "email":
        ip = await _public_ip(creds["host"], creds["port"])
        subject = _line(rows[0]) if len(rows) == 1 else f"Concilium: {len(rows)} avisos"
        await mailer.send(creds, ip, subject, _message(rows))
        return
    if provider in CHAT_PROVIDERS:
        url = creds.get("url") or f"https://api.telegram.org/bot{creds['token']}/sendMessage"
        await _post(url, json.dumps(_chat_body(provider, _message(rows), creds)).encode())
        return
    row = rows[0]
    payload = {
        "id": str(row["delivery_id"]),
        "event": row["event"],
        "occurred_at": row["created_at"].isoformat(),
        "actor": row["actor"],
        "target_id": row["target_id"],
        "data": row["data"],
        "url": _link(row["event"], row["target_id"]),
    }
    body = json.dumps(payload, ensure_ascii=False).encode()
    headers = {
        "X-Concilium-Event": row["event"],
        "X-Concilium-Delivery": payload["id"],
        "X-Concilium-Signature": signature(creds["secret"], body),
    }
    await _post(creds["url"], body, headers)


def _ping(p: Principal) -> dict[str, Any]:
    return {
        "delivery_id": uuid.uuid4(),
        "event": "ping",
        "created_at": datetime.now(UTC),
        "actor": p.actor,
        "target_id": "",
        "data": {},
    }


# ---------------------------------------------------------------- conectar


async def _settings(events: list[str], collection_id: str | None) -> dict[str, Any]:
    unknown = set(events) - set(EVENTS)
    if unknown:
        raise KBError(f"Aviso desconhecido: {', '.join(sorted(unknown))}.")
    if not events:
        raise KBError("Escolha pelo menos um aviso.")
    cid = parse_uuid(collection_id, "collection_id") if collection_id else None
    if cid and not await pool().fetchval("SELECT 1 FROM collections WHERE id = $1", cid):
        raise KBError("Pasta não encontrada.")
    # o id, e não o nome: renomear a pasta não desliga os avisos
    return {"events": [e for e in EVENTS if e in events], "collection_id": str(cid) if cid else None}


async def connect(
    p: Principal,
    provider: str,
    *,
    events: list[str],
    collection_id: str | None = None,
    url: str = "",
    token: str = "",
    chat_id: str = "",
    host: str = "",
    port: int = 587,
    user: str = "",
    password: str = "",
    sender: str = "",
    to: str = "",
) -> dict:
    """Manda um aviso de teste e, se o destino aceitar, grava cifrado. No webhook, devolve o segredo da
    assinatura uma única vez."""
    p.require("admin")
    if provider not in PROVIDERS:
        raise KBError(f"Provedor desconhecido: {provider}.")
    settings = await _settings(events, collection_id)
    integrations.require_key()
    if provider == "telegram":
        token, chat_id = token.strip(), chat_id.strip()
        if not TELEGRAM_TOKEN_RE.match(token):
            raise KBError("Token do bot inválido. Copie o token inteiro que o BotFather mostrou.")
        if not TELEGRAM_CHAT_RE.match(chat_id):
            raise KBError("O chat precisa ser um número (ex.: -1001234567890) ou @nome do canal.")
        creds: dict[str, Any] = {"token": token, "chat_id": chat_id}
        account = {"name": chat_id}
    elif provider == "email":
        creds = mailer.check(host, port, user, password, sender, to)
        account = {"name": ", ".join(creds["to"])}
    else:
        url = url.strip()
        account = {"name": _check_url(provider, url)}
        creds = {"url": url}
        if provider in WEBHOOK_PROVIDERS:
            creds["secret"] = secrets.token_urlsafe(32)
    await _send(provider, creds, [_ping(p)])
    out = await integrations.save_integration(
        p, provider, f"{NAMES[provider]} · {account['name']}", creds, account, settings
    )
    if "secret" in creds:
        out["signing_secret"] = creds["secret"]
    return out


async def _outgoing(p: Principal, integration_id: str) -> dict:
    row = await integrations.get_integration(p, integration_id)
    if row["provider"] not in PROVIDERS:
        raise KBError("Esta integração não envia avisos.")
    return row


async def update_settings(p: Principal, integration_id: str, events: list[str], collection_id: str | None) -> dict:
    p.require("admin")
    row = await _outgoing(p, integration_id)
    settings = await _settings(events, collection_id)
    async with pool().acquire() as conn, conn.transaction():
        await conn.execute("UPDATE integrations SET settings = $2 WHERE id = $1", uuid.UUID(row["id"]), settings)
        await audit(conn, p.actor, "integration.settings", row["id"], provider=row["provider"], **settings)
    return await integrations.get_integration(p, integration_id)


async def test(p: Principal, integration_id: str) -> dict:
    p.require("admin")
    row = await _outgoing(p, integration_id)
    iid = parse_uuid(integration_id, "integration_id")
    creds, _ = await integrations.credentials_of(iid)
    try:
        await _send(row["provider"], creds, [_ping(p)])
    except KBError as e:
        await integrations.mark(iid, str(e))
        raise
    await integrations.mark(iid, None)
    return {"sent": True}


# ---------------------------------------------------------------- entrada na fila (cartões)


def _card_event(kind: str, changes: dict[str, Any] | None, role: str | None) -> str | None:
    if kind == "card.create":
        return "card.created"
    changes = changes or {}
    if changes.get("blocked", (None, None))[1]:
        return "card.blocked"
    if "column" in changes:
        return {"done": "card.done", "review": "card.review"}.get(role or "", "card.moved")
    return None


BULK_ACTORS = ("integration:linear", "integration:jira", "integration:asana", "integration:clickup")


async def enqueue_card(
    conn: asyncpg.Connection, card_id: uuid.UUID | None, actor: str, kind: str, changes: dict[str, Any] | None
) -> None:
    """Chamado em todo evento de quadro, na mesma transação. (As notas entram por trigger, migração 015.)"""
    changed = changes or {}
    if actor in BULK_ACTORS:  # importação em lote não avisa cartão por cartão
        return
    if card_id is None or not (kind == "card.create" or "column" in changed or "blocked" in changed):
        return
    card = await conn.fetchrow(
        "SELECT c.title, c.blocked_reason, k.name AS column_name, k.role, b.name AS board, col.name AS collection, "
        "col.id AS collection_id "
        "FROM cards c JOIN board_columns k ON k.id = c.column_id JOIN boards b ON b.id = c.board_id "
        "JOIN collections col ON col.id = b.collection_id WHERE c.id = $1",
        card_id,
    )
    event = _card_event(kind, changes, card["role"]) if card else None
    if card is None or event is None:
        return
    data = {
        "title": card["title"],
        "board": card["board"],
        "column": card["column_name"],
        "collection": card["collection"],
    }
    if event == "card.blocked":
        data["reason"] = card["blocked_reason"]
    await conn.execute(
        "INSERT INTO outgoing_queue (integration_id, event, target_id, actor, data) "
        "SELECT id, $1, $2, $3, $4 FROM integrations WHERE disabled_at IS NULL AND settings->'events' ? $1 "
        "AND (settings->>'collection_id' IS NULL OR settings->>'collection_id' = $5)",
        event,
        str(card_id),
        actor,
        data,
        str(card["collection_id"]),
    )


# ---------------------------------------------------------------- worker


async def process_queue(limit: int = BATCH) -> int:
    """Envia o que está vencido. Reserva as linhas antes de enviar: dois processos não mandam o mesmo aviso."""
    rows = await pool().fetch(
        "UPDATE outgoing_queue SET next_at = now() + interval '10 minutes' WHERE id IN ("
        "  SELECT id FROM outgoing_queue WHERE done_at IS NULL AND next_at <= now() "
        "  ORDER BY id LIMIT $1 FOR UPDATE SKIP LOCKED) RETURNING *",
        limit,
    )
    by_dest: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for r in sorted(rows, key=lambda r: r["id"]):
        by_dest.setdefault(r["integration_id"], []).append(dict(r))
    # destinos em paralelo: um que não responde não atrasa os outros
    sent = await asyncio.gather(*(_deliver(iid, items) for iid, items in by_dest.items()))
    return sum(sent)


async def _deliver(iid: uuid.UUID, rows: list[dict[str, Any]]) -> int:
    ids = [r["id"] for r in rows]
    try:
        creds, integration = await integrations.credentials_of(iid)
    except KBError as e:  # desligada, ou a chave de cifra mudou: tentar de novo não resolve
        await pool().execute("UPDATE outgoing_queue SET done_at = now(), error = $2 WHERE id = ANY($1)", ids, str(e))
        await integrations.mark(iid, str(e))
        return 0
    provider = integration["provider"]
    batches = [rows] if provider in CHAT_PROVIDERS else [[r] for r in rows]
    sent = 0
    for i, batch in enumerate(batches):
        try:
            await _send(provider, creds, batch)
        except Exception as e:  # noqa: BLE001 — um destino fora do ar não derruba a fila
            error = str(e) if isinstance(e, KBError) else f"Falha no envio ({type(e).__name__})."
            logger.warning("avisos: envio ao %s falhou: %s", provider, error)
            await integrations.mark(iid, error)
            await _retry([r["id"] for r in batch], error)
            # o resto volta para a fila sem gastar tentativa: o destino está com problema agora
            rest = [r["id"] for b in batches[i + 1 :] for r in b]
            await pool().execute(
                "UPDATE outgoing_queue SET next_at = now() + interval '30 seconds' WHERE id = ANY($1)", rest
            )
            return sent
        await pool().execute(
            "UPDATE outgoing_queue SET done_at = now(), error = NULL WHERE id = ANY($1)", [r["id"] for r in batch]
        )
        sent += len(batch)
    await integrations.mark(iid, None)
    return sent


async def _retry(ids: list[int], error: str) -> None:
    """Espera crescente (20 s, 40 s, …); depois de MAX_ATTEMPTS desiste daquele aviso."""
    await pool().execute(
        "UPDATE outgoing_queue SET attempts = attempts + 1, error = $2, "
        "next_at = now() + make_interval(secs => least(3600, 10 * 2 ^ (attempts + 1))), "
        "done_at = CASE WHEN attempts + 1 >= $3 THEN now() END WHERE id = ANY($1)",
        ids,
        error[:500],
        MAX_ATTEMPTS,
    )


async def worker() -> None:
    """Laço de fundo (lifespan do app)."""
    while True:
        await asyncio.sleep(get_settings().sync_interval_seconds)
        try:
            await process_queue()
            await pool().execute(
                "DELETE FROM outgoing_queue WHERE done_at < now() - make_interval(days => $1)", KEEP_DAYS
            )
        except Exception:
            logger.exception("avisos: worker da fila falhou")
