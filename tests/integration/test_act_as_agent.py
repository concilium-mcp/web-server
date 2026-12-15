"""Conexão "Eu mesmo" agindo como um agente com agent_slug (plan-web-44).

O bug: conexão OAuth de um administrador (read/write/agents:manage) recebia "Só uma chave admin pode dar os
escopos..." ao chamar load_agent/save_session com o agent_slug de um agente que tem agents:manage — a regra
de GERIR agente era cobrada para AGIR como ele, e olhava o tipo da credencial (OAuth nunca tem admin).

Tudo pelo caminho real: fluxo OAuth completo até o token, Principal resolvido do token e as tools do MCP.
Usuários/coleções/agentes com prefixo "aa-" (o banco é compartilhado entre os módulos de integração).
"""

import base64
import hashlib
import secrets
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from mcp_rag_api import db, mcp_server
from mcp_rag_api.core import agents, dash_auth, oauth
from mcp_rag_api.main import app
from mcp_rag_api.security import DEV_PRINCIPAL as ROOT
from mcp_rag_api.security import Principal, create_api_key, resolve_bearer

CB = "https://claude.ai/api/mcp/auth_callback"
PASSWORD = "senha-segura-123"
PROJ, OTHER = "aa-proj", "aa-outra"


def _client(**kw) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://dash.test", **kw)


async def _dash(username: str, role: str) -> httpx.AsyncClient:
    await dash_auth.create_user(username, PASSWORD, role)
    client = _client(headers={"X-Requested-With": "fetch"})
    resp = await client.post("/dash/api/auth/login", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200
    return client


async def _decide(dash: httpx.AsyncClient, *, scopes, collections=(), allowed_agents=()) -> httpx.Response:
    """Registro → authorize → decisão na tela de consentimento (sem trocar o código)."""
    async with _client() as c:
        reg = await c.post(
            "/register",
            json={
                "redirect_uris": [CB],
                "client_name": "Claude Code",
                "token_endpoint_auth_method": "none",
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
            },
        )
        client_id = reg.json()["client_id"]
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        resp = await c.get(
            "/authorize",
            params={
                "response_type": "code",
                "client_id": client_id,
                "redirect_uri": CB,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "st",
                "scope": " ".join(scopes),
                "resource": oauth.resource_url(),
            },
        )
    request_id = parse_qs(urlparse(resp.headers["location"]).query)["request"][0]
    resp = await dash.post(
        f"/oauth/api/requests/{request_id}/decision",
        json={
            "approve": True,
            "scopes": list(scopes),
            "collections": list(collections),
            "agent_slug": None,
            "allowed_agents": list(allowed_agents),
        },
    )
    resp.client_id, resp.verifier = client_id, verifier  # type: ignore[attr-defined]
    return resp


async def _connect(dash: httpx.AsyncClient, *, scopes, collections=(), allowed_agents=()) -> str:
    """Conexão "Eu mesmo" completa; devolve o access token."""
    resp = await _decide(dash, scopes=scopes, collections=collections, allowed_agents=allowed_agents)
    assert resp.status_code == 200, resp.text
    code = parse_qs(urlparse(resp.json()["redirect"]).query)["code"][0]
    async with _client() as c:
        tok = await c.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": CB,
                "client_id": resp.client_id,  # type: ignore[attr-defined]
                "code_verifier": resp.verifier,  # type: ignore[attr-defined]
            },
        )
    assert tok.status_code == 200, tok.text
    return tok.json()["access_token"]


async def _principal(token: str) -> Principal:
    async with db.pool().acquire() as conn:
        return await resolve_bearer(conn, token)


def _ctx(p: Principal) -> SimpleNamespace:
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(scope={"kb.principal": p})))


async def _ctx_of(token: str) -> SimpleNamespace:
    return _ctx(await _principal(token))


async def _count(sql: str, *args) -> int:
    return await db.pool().fetchval(sql, *args)


@pytest.fixture(scope="module")
async def admin():
    client = await _dash("aa-admin", "admin")
    for name in (PROJ, OTHER):
        await client.post("/dash/api/collections", json={"name": name})
    for slug, scopes, cols in (
        ("aa-dev", ["read", "write", "agents:manage"], [PROJ]),  # o caso do bug: agente com agents:manage
        ("aa-boss", ["admin"], []),
        ("aa-reader", ["read"], [PROJ]),
        ("aa-other", ["read", "write"], [OTHER]),
    ):
        await agents.create_agent(ROOT, slug, slug, "prompt", allowed_collections=cols, scopes=scopes)
    yield client
    await client.aclose()


@pytest.fixture(scope="module")
async def editor(admin):
    client = await _dash("aa-editor", "editor")
    yield client
    await client.aclose()


# ---------------------------------------------------------------- o pedido


async def test_admin_connection_acts_as_agent_with_manage(admin):
    """Reproduz o bug: conexão read/write/agents:manage de admin + agente com agents:manage."""
    ctx = await _ctx_of(await _connect(admin, scopes=("read", "write", "agents:manage")))
    loaded = await mcp_server.load_agent(ctx, "aa-dev")
    assert loaded["agent"]["slug"] == "aa-dev"
    saved = await mcp_server.save_session(ctx, "sessão de teste", agent_slug="aa-dev")
    await mcp_server.remember(ctx, "o deploy é pelo Coolify", agent_slug="aa-dev")
    assert await mcp_server.recall(ctx, "deploy", agent_slug="aa-dev")
    await mcp_server.upsert_task(ctx, title="revisar MR", agent_slug="aa-dev")
    assert [t["title"] for t in await mcp_server.list_tasks(ctx, agent_slug="aa-dev")] == ["revisar MR"]

    # auditoria: quem agiu foi o agente, e quem estava do outro lado fica em via
    row = await db.pool().fetchrow(
        "SELECT actor, details FROM audit_log WHERE action = 'session.save' AND details->>'session_id' = $1",
        saved["session_id"],
    )
    assert row["actor"] == "agent:aa-dev"
    assert row["details"]["via"].startswith("dash:aa-admin · conexão Claude Code (")
    meta = await db.pool().fetchval("SELECT metadata FROM agent_sessions WHERE id = $1::uuid", saved["session_id"])
    assert meta["via"].startswith("dash:aa-admin")
    assert await _count("SELECT count(*) FROM audit_log WHERE action = 'agent.act_as' AND target = 'aa-dev'") >= 1


async def test_connection_without_manage_acts_as_agent(admin):
    ctx = await _ctx_of(await _connect(admin, scopes=("read", "write")))
    assert (await mcp_server.load_agent(ctx, "aa-dev"))["agent"]["slug"] == "aa-dev"
    await mcp_server.save_session(ctx, "sem agents:manage na conexão", agent_slug="aa-dev")


async def test_rest_agent_routes_act_as(admin):
    token = await _connect(admin, scopes=("read", "write"))
    async with _client() as c:
        resp = await c.post(
            "/agents/aa-dev/sessions", json={"summary": "pelo REST"}, headers={"Authorization": f"Bearer {token}"}
        )
    assert resp.status_code == 200, resp.text
    actor = await db.pool().fetchval(
        "SELECT actor FROM audit_log WHERE action = 'session.save' AND details->>'session_id' = $1",
        resp.json()["session_id"],
    )
    assert actor == "agent:aa-dev"


async def test_brief_in_act_as(admin):
    ctx = await _ctx_of(await _connect(admin, scopes=("read", "write")))
    await mcp_server.save_session(ctx, "última do brief", agent_slug="aa-dev")
    out = await mcp_server.get_project_brief(ctx, PROJ, agent_slug="aa-dev")
    assert "última do brief" in str(out)


# ---------------------------------------------------------------- escopos efetivos = interseção


async def test_effective_scopes_are_intersection(admin):
    rw = await _principal(await _connect(admin, scopes=("read", "write")))
    full = await _principal(await _connect(admin, scopes=("read", "write", "agents:manage")))
    ro = await _principal(await _connect(admin, scopes=("read",)))
    async with db.pool().acquire() as conn:
        assert (await agents.act_as(conn, rw, "aa-dev")).scopes == {"read", "write"}
        # agente admin + conexão OAuth: nunca vira admin, só o que a conexão tem
        assert (await agents.act_as(conn, full, "aa-boss")).scopes == {"read", "write", "agents:manage"}
        assert (await agents.act_as(conn, full, "aa-reader")).scopes == {"read"}
        derived = await agents.act_as(conn, full, "aa-dev")
    # o derivado É um agente: não faz act-as de novo nem é tratado como pessoa
    assert derived.kind == "agent" and derived.actor == "agent:aa-dev"
    assert derived.allowed_collections == (PROJ,)

    with pytest.raises(ToolError):  # conexão só leitura: gravar como o agente não
        await mcp_server.remember(_ctx(ro), "x", agent_slug="aa-dev")
    with pytest.raises(ToolError):  # agente só leitura: idem, mesmo com conexão read/write
        await mcp_server.remember(_ctx(rw), "x", agent_slug="aa-reader")
    with pytest.raises(ToolError):  # memória compartilhada pede agents:manage dos dois lados
        await mcp_server.remember(_ctx(rw), "compartilhada", shared=True, agent_slug="aa-dev")
    shared = await mcp_server.remember(_ctx(full), "compartilhada ok", shared=True, agent_slug="aa-boss")
    # memória compartilhada aparece no recall de todos os agentes: some daqui para não vazar a outros módulos
    await mcp_server.forget(_ctx(full), shared["memory_id"], agent_slug="aa-boss")
    # leitura funciona onde a escrita não: a chamada não é recusada inteira
    assert (await mcp_server.load_agent(_ctx(ro), "aa-dev"))["agent"]["slug"] == "aa-dev"


# ---------------------------------------------------------------- quem não pode


async def test_agent_outside_connection_is_403(admin):
    only_dev = await _ctx_of(await _connect(admin, scopes=("read", "write"), allowed_agents=("aa-dev",)))
    await mcp_server.load_agent(only_dev, "aa-dev")
    with pytest.raises(ToolError, match="não pode agir como"):
        await mcp_server.load_agent(only_dev, "aa-other")

    proj_only = await _ctx_of(await _connect(admin, scopes=("read", "write"), collections=(PROJ,)))
    await mcp_server.load_agent(proj_only, "aa-dev")
    for slug in ("aa-other", "aa-boss"):  # pastas fora (ou todas) não cabem numa conexão restrita
        with pytest.raises(ToolError, match="só alcança as coleções"):
            await mcp_server.load_agent(proj_only, slug)


async def test_editor_cannot_act_as_agent(admin, editor):
    ctx = await _ctx_of(await _connect(editor, scopes=("read", "write")))
    before = await _count("SELECT count(*) FROM agent_sessions")
    for slug in ("aa-dev", "aa-boss", "aa-reader"):
        with pytest.raises(ToolError, match="Só administradores"):
            await mcp_server.save_session(ctx, "escalada", agent_slug=slug)
        with pytest.raises(ToolError, match="Só administradores"):
            await mcp_server.load_agent(ctx, slug)
    with pytest.raises(ToolError, match="Só administradores"):
        await mcp_server.add_document(ctx, PROJ, "t", "c", agent_slug="aa-boss")
    assert await _count("SELECT count(*) FROM agent_sessions") == before


async def test_demoted_owner_loses_act_as(admin):
    await dash_auth.create_user("aa-demoted", PASSWORD, "admin")
    dash = _client(headers={"X-Requested-With": "fetch"})
    await dash.post("/dash/api/auth/login", json={"username": "aa-demoted", "password": PASSWORD})
    token = await _connect(dash, scopes=("read", "write"))
    await mcp_server.load_agent(await _ctx_of(token), "aa-dev")
    await db.pool().execute("UPDATE dash_users SET role = 'editor' WHERE username = 'aa-demoted'")
    with pytest.raises(ToolError, match="Só administradores"):
        await mcp_server.load_agent(await _ctx_of(token), "aa-dev")
    await dash.aclose()


async def test_archived_agent(admin):
    await agents.create_agent(ROOT, "aa-old", "aa-old", "prompt", allowed_collections=[PROJ], scopes=["read"])
    await agents.archive_agent(ROOT, "aa-old", "teste")
    ctx = await _ctx_of(await _connect(admin, scopes=("read", "write")))
    with pytest.raises(ToolError, match="arquivado"):
        await mcp_server.load_agent(ctx, "aa-old")


async def test_keys_keep_manager_path_and_cannot_impersonate(admin):
    """plan-web-30 continua de pé pelo MCP: chave agents:manage não grava no contexto de agente elevado,
    e agent_slug nas tools de autoria só vale para conexão de pessoa."""
    async with db.pool().acquire() as conn:
        key = await create_api_key(conn, label="aa-mgr", scopes=["read", "write", "agents:manage"])
        mgr = await resolve_bearer(conn, key["api_key"])
        agent_key = await agents.issue_agent_key(ROOT, "aa-other")
        other = await resolve_bearer(conn, agent_key["api_key"])
    before = await _count("SELECT count(*) FROM agent_memories")
    for slug in ("aa-boss", "aa-dev"):
        with pytest.raises(ToolError, match="Só uma chave admin"):
            await mcp_server.remember(_ctx(mgr), "injeção", agent_slug=slug)
        with pytest.raises(ToolError, match="Só uma chave admin"):
            await mcp_server.save_session(_ctx(mgr), "injeção", agent_slug=slug)
    assert await _count("SELECT count(*) FROM agent_memories") == before
    with pytest.raises(ToolError, match="só vale para uma conexão de pessoa"):
        await mcp_server.my_work(_ctx(mgr), agent_slug="aa-reader")
    with pytest.raises(ToolError, match="Um agente só age como ele mesmo"):
        await mcp_server.my_work(_ctx(other), agent_slug="aa-dev")
    await mcp_server.my_work(_ctx(other), agent_slug="aa-other")  # o próprio slug: sem efeito


# ---------------------------------------------------------------- gerir agente (D4)


async def test_manage_rule_uses_owner_role_but_never_grants_admin(admin, editor):
    ctx = await _ctx_of(await _connect(admin, scopes=("read", "write", "agents:manage")))
    await mcp_server.update_agent(ctx, "aa-dev", "nota", description="editado pela conexão OAuth")
    await mcp_server.create_agent(ctx, "aa-made", "aa-made", "prompt", scopes=["read", "agents:manage"])
    with pytest.raises(ToolError, match="Só uma chave admin pode dar o escopo 'admin'"):
        await mcp_server.create_agent(ctx, "aa-root", "aa-root", "prompt", scopes=["admin"])
    with pytest.raises(ToolError, match="Só uma chave admin"):  # cunharia uma chave admin
        await mcp_server.issue_agent_key(ctx, "aa-boss")
    async with db.pool().acquire() as conn:
        key = await create_api_key(conn, label="aa-mgr2", scopes=["agents:manage"])
        mgr = await resolve_bearer(conn, key["api_key"])
    with pytest.raises(ToolError, match="administrador da dash"):  # chave só-agents:manage: como hoje
        await mcp_server.update_agent(_ctx(mgr), "aa-dev", "nota", description="x")


# ---------------------------------------------------------------- autoria em documentos e cartões


async def test_documents_and_cards_written_as_agent(admin):
    ctx = await _ctx_of(await _connect(admin, scopes=("read", "write")))
    doc = await mcp_server.add_document(ctx, PROJ, "Nota do agente", "conteúdo", agent_slug="aa-dev")
    row = await db.pool().fetchrow(
        "SELECT created_by, updated_by FROM documents WHERE id = $1::uuid", doc["document_id"]
    )
    assert row["created_by"] == row["updated_by"] == "agent:aa-dev"
    via = await db.pool().fetchval(
        "SELECT details->>'via' FROM audit_log WHERE action = 'document.create' AND target = $1", doc["document_id"]
    )
    assert via.startswith("dash:aa-admin")
    # fora das pastas do agente (aa-dev só vê aa-proj): recusa, mesmo a conexão vendo tudo
    with pytest.raises(ToolError):
        await mcp_server.add_document(ctx, OTHER, "Fora", "x", agent_slug="aa-dev")

    board = await mcp_server.create_board(_ctx(ROOT), PROJ, "Quadro aa")
    card = await mcp_server.create_card(ctx, board["id"], "Cartão do agente", agent_slug="aa-dev")
    await mcp_server.start_card(ctx, card["id"], session="s1", agent_slug="aa-dev")
    claimed = await db.pool().fetchval("SELECT claimed_by FROM cards WHERE id = $1::uuid", card["id"])
    assert claimed == "agent:aa-dev"
    ev = await db.pool().fetchrow(
        "SELECT actor, via FROM board_events WHERE card_id = $1::uuid ORDER BY id DESC LIMIT 1", card["id"]
    )
    assert ev["actor"] == "agent:aa-dev" and ev["via"].startswith("dash:aa-admin")
    # agindo como agente, a pessoa não passa por cima da posse de outro (regra de pessoa não vale)
    with pytest.raises(ToolError):
        await mcp_server.start_card(ctx, card["id"], session="s2", agent_slug="aa-other")
    work = await mcp_server.my_work(ctx, agent_slug="aa-dev")
    assert any(c["id"] == card["id"] for c in work["holding"])


# ---------------------------------------------------------------- consentimento


async def test_consent_allowed_agents(admin, editor):
    resp = await _decide(admin, scopes=("read",), allowed_agents=("aa-nao-existe",))
    assert resp.status_code == 404
    resp = await _decide(editor, scopes=("read",), allowed_agents=("aa-dev",))
    assert resp.status_code == 403
    await _connect(admin, scopes=("read",), allowed_agents=("aa-dev", "aa-reader"))
    grants = (await admin.get("/dash/api/oauth/grants")).json()
    acting = [g["acting"] for g in grants if g["acting"] and not g["acting"]["all"]]
    assert {"agents": ["aa-dev", "aa-reader"], "all": False} in acting
