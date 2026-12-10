"""E-mail (SMTP com TLS de verdade, em memória), agenda iCalendar e webhook do Sentry."""

import asyncio
import datetime as dt
import email
import email.policy
import hashlib
import hmac
import json
import ssl

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from mcp_rag_api import db
from mcp_rag_api.config import get_settings
from mcp_rag_api.core import boards, calendar_feed, documents, mailer, outgoing, sentry_events
from mcp_rag_api.main import app
from mcp_rag_api.security import DEV_PRINCIPAL as ADMIN
from mcp_rag_api.security import KBError, NotFound

COLLECTION = "avisos-novos"
SECRET = "segredo-do-sentry-123456"


@pytest.fixture
async def board(monkeypatch):
    monkeypatch.setattr(get_settings(), "integrations_encryption_key", "k" * 40)
    await documents.create_collection(ADMIN, COLLECTION)
    await db.pool().execute("DELETE FROM integrations")
    out = await boards.create_board(ADMIN, COLLECTION, "Erros", columns=["A fazer", "Fazendo", "Feito"])
    yield out
    await db.pool().execute("DELETE FROM integrations")
    await db.pool().execute("DELETE FROM boards WHERE id = $1", documents.parse_uuid(out["id"]))


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


# ---------------------------------------------------------------- e-mail


def _certificate(tmp_path, name: str):
    key = ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(who)
        .issuer_name(who)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    path = tmp_path / f"{name}.pem"
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    path.write_bytes(private + cert.public_bytes(serialization.Encoding.PEM))
    return path


class Smtp:
    """Servidor SMTP mínimo: só aceita login depois do TLS."""

    def __init__(self, context: ssl.SSLContext, starttls: bool = True) -> None:
        self.context, self.starttls = context, starttls
        self.messages: list[email.message.EmailMessage] = []

    async def __call__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        secure = writer.get_extra_info("ssl_object") is not None
        writer.write(b"220 ola\r\n")
        try:
            while line := (await reader.readline()).decode().strip():
                verb = line.split()[0].upper()
                if verb == "EHLO":
                    extra = b"250-AUTH PLAIN\r\n" if secure else b"250-STARTTLS\r\n" if self.starttls else b""
                    writer.write(b"250-falso\r\n" + extra + b"250 8BITMIME\r\n")
                elif verb == "STARTTLS":
                    writer.write(b"220 vai\r\n")
                    await writer.drain()
                    await writer.start_tls(self.context)
                    secure = True
                elif verb == "AUTH":
                    good = line.endswith("AGFuYUBhY21lLmNvbQBjZXJ0YQ==")  # \0ana@acme.com\0certa
                    writer.write(b"235 ok\r\n" if secure and good else b"535 ana@acme.com recusada\r\n")
                elif verb == "DATA":
                    writer.write(b"354 manda\r\n")
                    raw = await reader.readuntil(b"\r\n.\r\n")
                    self.messages.append(email.message_from_bytes(raw[:-5], policy=email.policy.default))
                    writer.write(b"250 ok\r\n")
                else:
                    writer.write(b"250 ok\r\n")
                await writer.drain()
        except (ConnectionError, ssl.SSLError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


@pytest.fixture
async def smtp(tmp_path, monkeypatch):
    path = _certificate(tmp_path, "smtp.exemplo.com")
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(path)
    trusted = ssl.create_default_context(cafile=str(path))
    monkeypatch.setattr(mailer.ssl, "create_default_context", lambda: trusted)
    fake = Smtp(server_context)
    server = await asyncio.start_server(fake, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]

    async def public_ip(host: str, _port: int) -> str:
        return "127.0.0.1"  # o nome não existe no DNS: prova que a conexão usa o IP conferido

    monkeypatch.setattr(outgoing, "_public_ip", public_ip)
    direct = await asyncio.start_server(fake, "127.0.0.1", 0, ssl=server_context)
    fake.port, fake.tls_port = port, direct.sockets[0].getsockname()[1]
    monkeypatch.setattr(mailer, "PORTS", (port, fake.tls_port))
    monkeypatch.setattr(mailer, "TLS_PORT", fake.tls_port)
    yield fake
    server.close()
    direct.close()


def _mail(port: int, **kw) -> dict:
    base = {"host": "smtp.exemplo.com", "port": port, "user": "ana@acme.com", "password": "certa"}
    return base | {"to": "time@acme.com, bia@acme.com", "events": ["card.created"]} | kw


async def test_email_notices(board, smtp):
    out = await outgoing.connect(ADMIN, "email", **_mail(smtp.port))
    assert out["account"] == {"name": "time@acme.com, bia@acme.com"} and "certa" not in json.dumps(out, default=str)
    for title in ("Cartão\r\nBcc: x@evil.com", "Outro"):
        await boards.create_card(ADMIN, board["id"], title, description="sigiloso")
    assert await outgoing.process_queue() == 2
    test, notice = smtp.messages
    assert (test["from"], test["to"]) == ("ana@acme.com", "time@acme.com, bia@acme.com")
    assert notice["subject"] == "Concilium: 2 avisos" and notice["bcc"] is None
    body = notice.get_content()
    assert "Outro" in body and "sigiloso" not in body

    with pytest.raises(KBError, match="usuário ou a senha") as e:
        await outgoing.connect(ADMIN, "email", **_mail(smtp.port, password="errada"))
    assert "ana@acme.com" not in str(e.value)
    with pytest.raises(KBError, match="certificado"):  # o nome do certificado é conferido
        await outgoing.connect(ADMIN, "email", **_mail(smtp.port, host="outro.exemplo.com"))
    with pytest.raises(KBError, match="certificado"):
        await outgoing.connect(ADMIN, "email", **_mail(smtp.tls_port, host="outro.exemplo.com"))
    await outgoing.connect(ADMIN, "email", **_mail(smtp.tls_port))
    assert len(smtp.messages) == 3
    smtp.starttls = False
    with pytest.raises(KBError, match="STARTTLS"):
        await outgoing.connect(ADMIN, "email", **_mail(smtp.port))


async def test_email_refuses_bad_input_and_internal_hosts(board, monkeypatch):
    monkeypatch.setattr(get_settings(), "outgoing_allow_private", False)
    for bad in ({"host": "127.0.0.1\r\n"}, {"host": "localhost"}, {"to": "a@b"}, {"sender": "a@b.com\nBcc: c@d.com"}):
        with pytest.raises(KBError):
            await outgoing.connect(ADMIN, "email", **_mail(587, **bad))
    with pytest.raises(KBError, match="Porta"):
        await outgoing.connect(ADMIN, "email", **_mail(5432))
    with pytest.raises(KBError, match="rede interna"):
        await outgoing.connect(ADMIN, "email", **_mail(587, host="127.0.0.1"))


# ---------------------------------------------------------------- agenda


async def test_calendar_feed(board):
    long = "Entregar; a proposta, com ç " + "é" * 60
    await boards.create_card(ADMIN, board["id"], long, due="2026-12-24", description="sigiloso")
    await boards.create_card(ADMIN, board["id"], "Sem prazo")
    done = await boards.create_card(ADMIN, board["id"], "Pronto", due="2026-12-25")
    await boards.finish_card(ADMIN, done["id"], "ok")
    cid = str(await db.pool().fetchval("SELECT id FROM collections WHERE name = $1", COLLECTION))
    out = await calendar_feed.connect(ADMIN, cid)
    path = httpx.URL(out["url"]).path
    async with _client() as c:
        r = await c.get(path)
        assert r.headers["content-type"].startswith("text/calendar") and "no-store" in r.headers["cache-control"]
        assert (await c.get("/integrations/calendar/errado.ics")).status_code == 404
    assert all(len(line.encode()) <= 75 for line in r.text.split("\r\n"))
    text = r.text.replace("\r\n ", "")
    assert text.count("BEGIN:VEVENT") == 1 and "sigiloso" not in text
    assert "DTSTART;VALUE=DATE:20261224\r\nDTEND;VALUE=DATE:20261225\r\n" in text
    assert "SUMMARY:Entregar\\; a proposta\\, com ç " + "é" * 60 in text
    saved = await db.pool().fetchval("SELECT account FROM integrations")
    assert saved["read_at"]
    await calendar_feed.connect(ADMIN)  # endereço novo desliga o anterior
    with pytest.raises(NotFound):
        await calendar_feed.feed(path.rsplit("/", 1)[1].removesuffix(".ics"))


# ---------------------------------------------------------------- Sentry


def _issue(n: int = 1, **kw) -> dict:
    return {
        "id": str(n),
        "shortId": f"SITE-{n}",
        "title": "TypeError: x is\nundefined",
        "culprit": "pay/checkout.js",
        "web_url": f"https://acme.sentry.io/issues/{n}/",
        "level": "error",
        "priority": "high",
        "project": {"name": "site"},
    } | kw


async def _hook(action: str, issue: dict, secret: str = SECRET, resource: str = "issue") -> httpx.Response:
    body = json.dumps({"action": action, "data": {"issue": issue}}).encode()
    sign = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    headers = {"sentry-hook-resource": resource, "sentry-hook-signature": sign, "content-type": "application/json"}
    async with _client() as c:
        return await c.post("/integrations/sentry/webhook", content=body, headers=headers)


async def test_sentry_issue_becomes_card(board, monkeypatch):
    assert (await _hook("created", _issue())).status_code == 404
    with pytest.raises(KBError, match="quadro"):
        await sentry_events.connect(ADMIN, SECRET, "00000000-0000-0000-0000-000000000000")
    iid = (await sentry_events.connect(ADMIN, SECRET, board["id"]))["id"]
    assert (await _hook("created", _issue(), secret="outro")).status_code == 401
    # reenvio simultâneo: um cartão só
    both = await asyncio.gather(_hook("created", _issue()), _hook("created", _issue()))
    assert sorted(r.json()["result"] for r in both) == ["created", "ignored"]
    row = await db.pool().fetchrow("SELECT id, title FROM cards WHERE board_id = $1", documents.parse_uuid(board["id"]))
    card = await boards.get_card(ADMIN, str(row["id"]))
    assert (card["title"], card["labels"]) == ("TypeError: x is undefined", ["sentry"])
    assert card["description"] == (
        "Sentry SITE-1 · Projeto: site · Nível: error · Prioridade: high\n"
        "Onde: pay/checkout.js\nhttps://acme.sentry.io/issues/1/"
    )
    assert (await _hook("resolved", _issue())).json() == {"result": "finished"}
    assert (await boards.get_card(ADMIN, str(row["id"])))["column"] == "Feito"
    await _hook("unresolved", _issue())
    assert (await boards.get_card(ADMIN, str(row["id"])))["column"] == "A fazer"
    await sentry_events.update_settings(ADMIN, iid, board["id"], False)
    assert (await _hook("resolved", _issue())).json() == {"result": "logged"}
    assert (await boards.get_card(ADMIN, str(row["id"])))["column"] == "A fazer"
    assert (await _hook("created", _issue(9), resource="comment")).json() == {"result": "ignored"}

    monkeypatch.setattr(sentry_events, "MAX_PER_HOUR", 1)
    assert (await _hook("created", _issue(2))).json() == {"result": "failed"}
    assert "em uma hora" in await db.pool().fetchval("SELECT last_error FROM integrations")
