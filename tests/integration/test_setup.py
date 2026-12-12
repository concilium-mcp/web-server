"""Instalação fácil (plan-web-43): assistente /setup, configurações de embeddings pela tela e 503 sem provedor.

Roda contra Postgres real (ver tests/integration/conftest.py). O banco é compartilhado com os outros
módulos, que já criaram usuários: o "ainda não há usuário" do primeiro admin é simulado no _has_users.
Usuários com prefixo "setup-".
"""

import httpx
import pytest

from mcp_rag_api.config import get_settings, overrides, set_overrides
from mcp_rag_api.core import app_settings, dash_auth, first_run, reindex
from mcp_rag_api.core.embeddings import get_embedder
from mcp_rag_api.db import pool
from mcp_rag_api.main import app

DASH_HEADERS = {"X-Requested-With": "fetch"}


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://setup.test", headers=DASH_HEADERS)


@pytest.fixture(autouse=True)
async def clean_settings():
    """Cada teste começa só com o .env de teste (EMBEDDING_PROVIDER=fake) e termina sem valor salvo."""
    await pool().execute("DELETE FROM app_settings")
    set_overrides({})
    get_embedder.cache_clear()
    yield
    await pool().execute("DELETE FROM app_settings")
    set_overrides({})
    get_embedder.cache_clear()


@pytest.fixture(scope="module")
async def admin():
    await dash_auth.create_user("setup-admin", "senha-do-admin-1", "admin")
    async with _client() as client:
        resp = await client.post(
            "/dash/api/auth/login", json={"username": "setup-admin", "password": "senha-do-admin-1"}
        )
        assert resp.status_code == 200
        yield client


@pytest.fixture(scope="module")
async def viewer():
    await dash_auth.create_user("setup-viewer", "senha-do-viewer-1", "viewer")
    async with _client() as client:
        resp = await client.post(
            "/dash/api/auth/login", json={"username": "setup-viewer", "password": "senha-do-viewer-1"}
        )
        assert resp.status_code == 200
        yield client


# ---------------------------------------------------------------- primeiro admin


async def test_setup_page_is_served():
    async with _client() as c:
        resp = await c.get("/setup")
    assert resp.status_code == 200
    assert "js/setup.js" in resp.text
    assert resp.headers["Cache-Control"] == "no-store"


async def test_status_reports_what_is_missing(admin, monkeypatch):
    async with _client() as c:
        status = (await c.get("/setup/api/status")).json()
        assert status["needs_admin"] is False  # o fixture admin já criou um usuário
        assert status["embeddings_configured"] is True  # fake
        assert status["public_url"] == get_settings().public_url.rstrip("/")

        async def no_users(_conn):
            return False

        monkeypatch.setattr(first_run, "_has_users", no_users)
        assert (await c.get("/setup/api/status")).json()["needs_admin"] is True


async def test_first_admin_needs_the_setup_token(monkeypatch):
    async def no_users(_conn):
        return False

    monkeypatch.setattr(first_run, "_has_users", no_users)
    body = {"token": "errado", "username": "setup-first", "password": "senha-do-primeiro-1"}
    async with _client() as c:
        resp = await c.post("/setup/api/admin", json=body)
    assert resp.status_code == 400
    assert "Código de instalação inválido" in resp.json()["detail"]
    assert await pool().fetchval("SELECT count(*) FROM dash_users WHERE username = 'setup-first'") == 0


async def test_first_admin_is_created_once_and_logged_in(monkeypatch):
    async def no_users(_conn):
        return False

    monkeypatch.setattr(first_run, "_has_users", no_users)
    body = {"token": first_run.setup_token(), "username": "Setup-First", "password": "senha-do-primeiro-1"}
    async with _client() as c:
        resp = await c.post("/setup/api/admin", json=body)
        assert resp.status_code == 200, resp.text
        assert resp.json()["role"] == "admin"
        assert "dash_session" in resp.cookies
        me = await c.get("/dash/api/auth/me")
        assert me.json() == {**me.json(), "username": "setup-first", "role": "admin"}
    action = await pool().fetchval("SELECT action FROM audit_log WHERE target = 'setup-first' ORDER BY id DESC LIMIT 1")
    assert action == "dash.setup.admin_created"

    # com usuário no banco, a rota recusa mesmo com o código certo
    monkeypatch.undo()
    body = {"token": first_run.setup_token(), "username": "setup-second", "password": "senha-do-segundo-1"}
    async with _client() as c:
        resp = await c.post("/setup/api/admin", json=body)
    assert resp.status_code == 400
    assert "já tem um administrador" in resp.json()["detail"]


async def test_first_admin_requires_csrf_header():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://setup.test") as c:
        resp = await c.post("/setup/api/admin", json={"token": "x", "username": "a", "password": "b"})
    assert resp.status_code == 403


# ---------------------------------------------------------------- configurações de embeddings


async def test_settings_are_admin_only(viewer):
    assert (await viewer.get("/dash/api/settings/embeddings")).status_code == 403
    resp = await viewer.put("/dash/api/settings/embeddings", json={"provider": "huggingface", "api_key": "x"})
    assert resp.status_code == 403


async def test_view_never_returns_keys(admin, monkeypatch):
    set_overrides({"hf_api_key": "hf-segredo"})
    view = (await admin.get("/dash/api/settings/embeddings")).json()
    assert "hf-segredo" not in str(view)
    assert view["keys"]["huggingface"] == {"set": True, "source": "dashboard"}
    assert view["keys"]["voyage"]["set"] is False
    assert view["provider"] == "fake" and view["configured"] is True
    assert "huggingface" in view["providers"] and "fake" not in view["providers"]


async def test_test_and_save_use_the_provider_and_persist(admin, monkeypatch):
    calls = []

    async def fake_embed(self, texts, input_type="document"):
        calls.append((self.name, texts))
        return [[0.0] * 1024 for _ in texts]

    from mcp_rag_api.core import embeddings

    monkeypatch.setattr(embeddings.HuggingFaceProvider, "embed", fake_embed)
    body = {"provider": "huggingface", "api_key": "hf-nova-chave", "model": ""}

    resp = await admin.post("/dash/api/settings/embeddings/test", json=body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True
    assert get_settings().embedding_provider == "fake"  # testar não troca nada

    resp = await admin.put("/dash/api/settings/embeddings", json=body)
    assert resp.status_code == 200, resp.text
    assert resp.json()["changed"] is True
    assert get_settings().embedding_provider == "huggingface"
    assert get_settings().hf_api_key == "hf-nova-chave"
    assert isinstance(get_embedder(), embeddings.HuggingFaceProvider)
    assert len(calls) == 2

    stored = await pool().fetchval("SELECT value FROM app_settings WHERE key = 'hf_api_key'")
    if get_settings().integrations_encryption_key:
        assert stored.startswith("enc:v1:")
    # o próximo boot lê do banco
    set_overrides({})
    await app_settings.load()
    assert get_settings().hf_api_key == "hf-nova-chave"
    audit = await pool().fetchrow("SELECT details FROM audit_log WHERE action = 'settings.update' ORDER BY id DESC")
    assert "hf-nova-chave" not in str(audit["details"])


async def test_own_server_is_saved_and_switching_back_clears_its_address(admin, monkeypatch):
    async def fake_embed(self, texts, input_type="document"):
        return [[0.0] * 1024 for _ in texts]

    from mcp_rag_api.core import embeddings

    monkeypatch.setattr(embeddings.HuggingFaceProvider, "embed", fake_embed)
    body = {"provider": "tei", "api_key": "tei-key", "model": "", "api_url": "http://embeddings/"}
    resp = await admin.put("/dash/api/settings/embeddings", json=body)
    assert resp.status_code == 200, resp.text
    s = get_settings()
    assert (s.embedding_provider, s.embedding_api_url, s.embedding_api_key) == ("tei", "http://embeddings", "tei-key")
    assert isinstance(get_embedder(), embeddings.TEIProvider)
    view = (await admin.get("/dash/api/settings/embeddings")).json()
    assert view["api_url"] == "http://embeddings"
    assert view["keys"]["tei"] == {"set": True, "source": "dashboard"}
    assert "tei-key" not in str(view)

    # de volta ao Hugging Face: o endereço do servidor próprio deixa de valer
    resp = await admin.put(
        "/dash/api/settings/embeddings", json={"provider": "huggingface", "api_key": "hf-x", "model": ""}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["changed"] is False  # mesmo bge-m3: não pede reindexação
    assert "embedding_api_url" not in overrides()
    assert get_settings().embedding_api_url == ""


async def test_own_server_without_address_is_a_400(admin):
    resp = await admin.post("/dash/api/settings/embeddings/test", json={"provider": "tei", "model": ""})
    assert resp.status_code == 400
    assert "http" in resp.json()["detail"]


async def test_keys_are_sealed_when_there_is_an_encryption_key(monkeypatch):
    monkeypatch.setenv("INTEGRATIONS_ENCRYPTION_KEY", "k" * 40)
    get_settings.cache_clear()
    try:
        await app_settings._save({"hf_api_key": "hf-cifrada"}, "test")
        stored = await pool().fetchval("SELECT value FROM app_settings WHERE key = 'hf_api_key'")
        assert stored.startswith("enc:v1:") and "hf-cifrada" not in stored
        assert get_settings().hf_api_key == "hf-cifrada"
    finally:
        monkeypatch.delenv("INTEGRATIONS_ENCRYPTION_KEY")
        get_settings.cache_clear()
    # sem a chave de cifra, o valor cifrado é ignorado (log de erro) em vez de quebrar o boot
    await app_settings.load()
    assert get_settings().hf_api_key != "hf-cifrada"


async def test_failed_test_is_a_clear_400_and_saves_nothing(admin, monkeypatch):
    from mcp_rag_api.core import embeddings

    async def refused(self, texts, input_type="document"):
        request = httpx.Request("POST", "https://hf.test")
        raise httpx.HTTPStatusError("401", request=request, response=httpx.Response(401, request=request))

    monkeypatch.setattr(embeddings.HuggingFaceProvider, "embed", refused)
    body = {"provider": "huggingface", "api_key": "hf-errada"}
    resp = await admin.put("/dash/api/settings/embeddings", json=body)
    assert resp.status_code == 400
    assert "recusou a chave" in resp.json()["detail"]
    assert "hf-errada" not in resp.text
    assert await pool().fetchval("SELECT count(*) FROM app_settings") == 0
    assert get_settings().embedding_provider == "fake"


async def test_missing_key_is_reported(admin):
    resp = await admin.post("/dash/api/settings/embeddings/test", json={"provider": "voyage"})
    assert resp.status_code == 400
    assert "Informe a chave" in resp.json()["detail"]
    resp = await admin.post("/dash/api/settings/embeddings/test", json={"provider": "fake"})
    assert resp.status_code == 400


async def test_reset_goes_back_to_env(admin):
    set_overrides({"embedding_provider": "huggingface", "hf_api_key": "x"})
    await app_settings._save({"embedding_provider": "huggingface", "hf_api_key": "x"}, "test")
    resp = await admin.delete("/dash/api/settings/embeddings")
    assert resp.status_code == 200
    assert resp.json()["provider"] == "fake" and resp.json()["saved"] is False


# ---------------------------------------------------------------- sem provedor: 503


async def test_writes_answer_503_without_embeddings(admin):
    # provedor salvo sem chave (como uma instalação nova sem .env): o servidor segue de pé
    set_overrides({"embedding_provider": "voyage", "voyage_api_key": ""})
    get_embedder.cache_clear()
    status = (await admin.get("/setup/api/status")).json()
    assert status["embeddings_configured"] is False
    resp = await admin.post("/dash/api/notes", json={"collection": "setup-col", "title": "Nota", "content": "texto"})
    assert resp.status_code == 503
    assert "Embeddings não configurados" in resp.json()["detail"]
    resp = await admin.post("/dash/api/settings/reindex")
    assert resp.status_code == 400


# ---------------------------------------------------------------- reindexação pela tela


async def test_reindex_job_runs_in_background(admin):
    resp = await admin.post("/dash/api/settings/reindex")
    assert resp.status_code == 200
    assert resp.json()["status"] in ("running", "done")
    await reindex._task
    status = (await admin.get("/dash/api/settings/reindex")).json()
    assert status["status"] == "done", status
    assert status["done"] == status["total"] == status["result"]["documents"]
