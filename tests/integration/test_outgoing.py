"""Avisos de saída (webhook, Slack, Discord, Teams, Telegram) contra um destino falso em memória."""

import json

import httpx
import pytest

from mcp_rag_api import db
from mcp_rag_api.config import get_settings
from mcp_rag_api.core import boards, dash_auth, documents, folders, integrations, outgoing
from mcp_rag_api.main import app
from mcp_rag_api.security import DEV_PRINCIPAL as ADMIN
from mcp_rag_api.security import KBError

COLLECTION = "avisos"
ALL = list(outgoing.EVENTS)
HOOK = "https://hooks.exemplo.com/abc?token=segredo-da-url"


class Dest:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, headers={"location": "https://outro.exemplo.com"})

    def bodies(self) -> list[dict]:
        return [json.loads(r.content) for r in self.requests]


@pytest.fixture
async def dest(monkeypatch):
    monkeypatch.setattr(get_settings(), "integrations_encryption_key", "k" * 40)
    monkeypatch.setattr(get_settings(), "outgoing_allow_private", False)
    d = Dest()
    monkeypatch.setattr(outgoing, "_transport", httpx.MockTransport(d))

    async def resolve(host: str, port: int) -> list[str]:
        return ["93.184.215.14"]

    monkeypatch.setattr(outgoing, "_resolve", resolve)
    await documents.create_collection(ADMIN, COLLECTION)
    await db.pool().execute("DELETE FROM integrations")
    yield d
    await db.pool().execute("DELETE FROM integrations")


async def _board(name: str, collection: str = COLLECTION) -> dict:
    return await boards.create_board(ADMIN, collection, name, columns=["A fazer", "Fazendo", "Revisão", "Feito"])


async def _collection_id(name: str) -> str:
    return str(await db.pool().fetchval("SELECT id FROM collections WHERE name = $1", name))


async def test_webhook_signed_and_pinned_to_checked_ip(dest):
    out = await outgoing.connect(ADMIN, "webhook", events=ALL, url=HOOK)
    ping = dest.requests[0]
    assert ping.url.host == "93.184.215.14"
    assert ping.headers["host"] == "hooks.exemplo.com"
    assert ping.extensions["sni_hostname"] == "hooks.exemplo.com"
    assert json.loads(ping.content)["event"] == "ping"
    assert ping.headers["x-concilium-signature"] == outgoing.signature(out["signing_secret"], ping.content)

    board = await _board("Webhook")
    card = await boards.create_card(ADMIN, board["id"], "Publicar site", description="texto sigiloso")
    await boards.finish_card(ADMIN, card["id"], "pronto")
    assert await outgoing.process_queue() == 2
    created, done = dest.bodies()[1:]
    assert (created["event"], done["event"]) == ("card.created", "card.done")
    assert done["data"] == {"title": "Publicar site", "board": "Webhook", "column": "Feito", "collection": COLLECTION}
    assert "sigiloso" not in dest.requests[1].content.decode()
    assert await outgoing.process_queue() == 0


async def test_secret_never_comes_back(dest):
    await outgoing.connect(ADMIN, "webhook", events=ALL, url=HOOK)
    listed = json.dumps(await integrations.list_integrations(ADMIN))
    assert "segredo-da-url" not in listed and "signing_secret" not in listed and "credentials" not in listed
    stored = await db.pool().fetchval("SELECT credentials FROM integrations")
    assert stored.startswith("enc:v1:") and "segredo" not in stored


async def test_events_and_folder_filter_survives_rename(dest):
    await documents.create_collection(ADMIN, "avisos-outra")
    cid = await _collection_id("avisos-outra")
    await outgoing.connect(ADMIN, "webhook", events=["card.blocked", "card.review"], collection_id=cid, url=HOOK)
    await folders.rename_collection(ADMIN, "avisos-outra", "avisos-renomeada")
    here, other = await _board("Aqui"), await _board("Outra", "avisos-renomeada")
    for b in (here, other):
        card = await boards.create_card(ADMIN, b["id"], f"Cartão {b['name']}")
        await boards.block_card(ADMIN, card["id"], "sem acesso")
        await boards.block_card(ADMIN, card["id"], "")
        await boards.submit_card(ADMIN, card["id"], "olhar")
    assert await outgoing.process_queue() == 2
    blocked, review = dest.bodies()[1:]
    assert blocked["event"] == "card.blocked" and blocked["data"]["reason"] == "sem acesso"
    assert review["event"] == "card.review" and review["data"]["title"] == "Cartão Outra"


async def test_notes_enter_by_trigger_and_edits_wait(dest):
    await outgoing.connect(ADMIN, "webhook", events=ALL, url=HOOK)
    doc = await documents.add_document(ADMIN, COLLECTION, "Nota do aviso", "conteúdo sigiloso da nota")
    assert await outgoing.process_queue() == 1
    body = dest.bodies()[-1]
    assert body["event"] == "note.created" and body["data"] == {"title": "Nota do aviso", "collection": COLLECTION}
    assert body["url"].endswith(f"/dashboard#/notes/{doc['document_id']}")
    for n in range(3):
        await documents.update_document(ADMIN, doc["document_id"], "edição", content=f"texto novo {n}")
    assert await outgoing.process_queue() == 0  # espera as edições pararem
    assert await db.pool().fetchval("SELECT count(*) FROM outgoing_queue WHERE done_at IS NULL") == 1
    await db.pool().execute("UPDATE outgoing_queue SET next_at = now() WHERE done_at IS NULL")
    assert await outgoing.process_queue() == 1
    assert dest.bodies()[-1]["event"] == "note.updated"


@pytest.mark.parametrize(
    ("provider", "url", "text_of"),
    [
        ("slack", "https://hooks.slack.com/services/T/B/x", lambda b: b["text"]),
        ("discord", "https://discord.com/api/webhooks/1/x", lambda b: b["content"]),
        (
            "teams",
            "https://x.webhook.office.com/abc",
            lambda b: "\n".join(i["text"] for i in b["attachments"][0]["content"]["body"]),
        ),
    ],
)
async def test_chat_groups_pending_in_one_message(dest, provider, url, text_of):
    await outgoing.connect(ADMIN, provider, events=["card.created"], url=url)
    board = await _board(f"Canal {provider}")
    for n in range(12):
        await boards.create_card(ADMIN, board["id"], f"<!channel> @everyone {n}")
    assert await outgoing.process_queue() == 12
    assert len(dest.requests) == 2  # o teste da conexão e uma mensagem só
    body = dest.bodies()[-1]
    assert "e mais 2" in text_of(body)
    if provider == "slack":
        assert "<!channel>" not in body["text"]
    if provider == "discord":
        assert body["allowed_mentions"] == {"parse": []}


async def test_telegram(dest):
    token = "123456:" + "A" * 35
    await outgoing.connect(ADMIN, "telegram", events=ALL, token=token, chat_id="-1001234")
    assert dest.requests[0].url.path == f"/bot{token}/sendMessage"
    assert dest.bodies()[0]["chat_id"] == "-1001234"
    for bad in ({"token": "x", "chat_id": "1"}, {"token": token, "chat_id": "https://t.me/x"}):
        with pytest.raises(KBError):
            await outgoing.connect(ADMIN, "telegram", events=ALL, **bad)


async def test_failure_retries_then_gives_up_without_leaking_url(dest):
    out = await outgoing.connect(ADMIN, "webhook", events=["card.created"], url=HOOK)
    board = await _board("Falha")
    await boards.create_card(ADMIN, board["id"], "Um")
    dest.status = 500
    for _ in range(outgoing.MAX_ATTEMPTS):
        await db.pool().execute("UPDATE outgoing_queue SET next_at = now() WHERE done_at IS NULL")
        assert await outgoing.process_queue() == 0
    row = await db.pool().fetchrow("SELECT * FROM outgoing_queue")
    assert row["attempts"] == outgoing.MAX_ATTEMPTS and row["done_at"] is not None
    err = (await integrations.get_integration(ADMIN, out["id"]))["last_error"]
    assert "HTTP 500" in err and "segredo" not in err
    dest.status = 200
    await outgoing.test(ADMIN, out["id"])
    assert (await integrations.get_integration(ADMIN, out["id"]))["last_error"] is None


async def test_connect_refuses_bad_destinations(dest, monkeypatch):
    for provider, url in [
        ("webhook", "http://hooks.exemplo.com/x"),
        ("webhook", "https://user:senha@hooks.exemplo.com/x"),
        ("webhook", "file:///etc/passwd"),
        ("slack", "https://hooks.slack.com.atacante.com/x"),
        ("make", "https://atacantemake.com/x"),
        ("webhook", "https://hooks.exemplo.com:99999/x"),
    ]:
        with pytest.raises(KBError):
            await outgoing.connect(ADMIN, provider, events=ALL, url=url)
    assert dest.requests == []
    dest.status = 302  # não segue redirecionamento
    with pytest.raises(KBError, match="302"):
        await outgoing.connect(ADMIN, "webhook", events=ALL, url=HOOK)
    assert len(dest.requests) == 1
    dest.status = 200

    for ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "100.64.0.1", "::1", "::ffff:127.0.0.1", "fd00::1"):

        async def resolve(host: str, port: int, ip: str = ip) -> list[str]:
            return ["93.184.215.14", ip]

        monkeypatch.setattr(outgoing, "_resolve", resolve)
        with pytest.raises(KBError, match="rede interna"):
            await outgoing.connect(ADMIN, "webhook", events=ALL, url=HOOK)
    assert len(dest.requests) == 1
    assert await integrations.list_integrations(ADMIN) == []

    monkeypatch.setattr(get_settings(), "outgoing_allow_private", True)
    await outgoing.connect(ADMIN, "n8n", events=ALL, url="http://n8n:5678/webhook/x")
    assert dest.requests[-1].url.host == "n8n"


async def test_disconnect_clears_queue(dest):
    out = await outgoing.connect(ADMIN, "webhook", events=ALL, url=HOOK)
    board = await _board("Desliga")
    await boards.create_card(ADMIN, board["id"], "Um")
    await integrations.disconnect(ADMIN, out["id"])
    assert await outgoing.process_queue() == 0
    assert len(dest.requests) == 1


async def test_api_is_admin_only(dest):
    body = {"events": ["card.done"], "url": HOOK}
    for role, expected in (("editor", 403), ("admin", 200)):
        await dash_auth.create_user(f"{role}-avisos", "senha-bem-comprida-avisos", role)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://dash.test",
            headers={"X-Requested-With": "fetch"},
        ) as c:
            login = {"username": f"{role}-avisos", "password": "senha-bem-comprida-avisos"}
            assert (await c.post("/dash/api/auth/login", json=login)).status_code == 200
            r = await c.post("/dash/api/integrations/outgoing/webhook", json=body)
            assert r.status_code == expected, r.text
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://dash.test", headers={"X-Requested-With": "fetch"}
    ) as c:
        await c.post("/dash/api/auth/login", json=login)
        iid = r.json()["id"]
        r = await c.put(f"/dash/api/integrations/{iid}/notices", json={"events": ["note.created"]})
        assert r.json()["settings"] == {"events": ["note.created"], "collection_id": None}
        # o painel filtra por pasta com o id que vem na árvore
        tree = (await c.get("/dash/api/folders")).json()
        folder = next(x for x in tree["collections"] if x["name"] == COLLECTION)
        r = await c.put(
            f"/dash/api/integrations/{iid}/notices", json={"events": ["note.created"], "collection_id": folder["id"]}
        )
        assert r.json()["settings"]["collection_id"] == await _collection_id(COLLECTION)
        assert (await c.put(f"/dash/api/integrations/{iid}/notices", json={"events": []})).status_code == 400
        assert (await c.post(f"/dash/api/integrations/{iid}/test")).json() == {"sent": True}
