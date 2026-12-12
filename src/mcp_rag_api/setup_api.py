"""Assistente de primeira execução e configurações do servidor (plan-web-43).

- /setup: página própria (fora da SPA), como a tela de consentimento do OAuth.
- /setup/api/status e /setup/api/admin: anônimas. A criação do admin exige o código de instalação do log.
- /dash/api/settings/*: só admin, com a sessão da dash. Embeddings (ver, testar, salvar, voltar ao .env)
  e reindexação com progresso.
"""

from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .config import embeddings_issue, get_settings, oauth_issue
from .core import app_settings, first_run, reindex
from .core.dash_auth import DashUser
from .dashboard_api import _start_session, require_admin, require_csrf_header
from .security import KBError

STATIC_DIR = Path(__file__).resolve().parent / "static"

setup_router = APIRouter(tags=["setup"], dependencies=[Depends(require_csrf_header)])


@setup_router.get("/setup", include_in_schema=False)
async def setup_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "setup" / "setup.html", headers={"Cache-Control": "no-store"})


@setup_router.get("/setup/api/status", include_in_schema=False)
async def setup_status() -> dict:
    """O que falta configurar. Anônima: a página decide o passo antes de haver sessão."""
    return {
        "needs_admin": await first_run.needs_admin(),
        "embeddings_configured": embeddings_issue() is None,
        "public_url": get_settings().public_url.rstrip("/"),
        "oauth": oauth_issue() is None,
    }


class FirstAdminIn(BaseModel):
    # rota anônima: tetos como os do login
    token: str = Field(max_length=200)
    username: str = Field(max_length=254)
    password: str = Field(max_length=1024)


@setup_router.post("/setup/api/admin", include_in_schema=False)
async def setup_admin(body: FirstAdminIn, request: Request, response: Response) -> dict:
    user = await first_run.create_first_admin(body.token, body.username, body.password)
    return await _start_session(DashUser(**user), request, response)


# ---------------------------------------------------------------- configurações (admin)

settings_router = APIRouter(
    prefix="/dash/api/settings",
    tags=["dashboard-settings"],
    dependencies=[Depends(require_csrf_header)],
)


class EmbeddingsIn(BaseModel):
    provider: str = Field(max_length=40)
    # vazia = manter a chave já salva (ou a do .env)
    api_key: str | None = Field(default=None, max_length=1000)
    model: str | None = Field(default=None, max_length=200)
    # só para o servidor próprio (tei)
    api_url: str | None = Field(default=None, max_length=500)


@settings_router.get("/embeddings")
async def get_embeddings(_admin: DashUser = Depends(require_admin)) -> dict:
    return await app_settings.embeddings_view()


@settings_router.post("/embeddings/test")
async def test_embeddings(body: EmbeddingsIn, _admin: DashUser = Depends(require_admin)) -> dict:
    return await app_settings.test_embeddings(
        app_settings.candidate(body.provider, body.api_key, body.model, body.api_url)
    )


@settings_router.put("/embeddings")
async def save_embeddings(body: EmbeddingsIn, admin: DashUser = Depends(require_admin)) -> dict:
    if reindex.job_status().get("status") == "running":
        raise KBError("Espere a reindexação terminar para trocar o provedor.")
    return await app_settings.save_embeddings(
        body.provider, body.api_key, body.model, f"dash:{admin.username}", body.api_url
    )


@settings_router.delete("/embeddings")
async def reset_embeddings(admin: DashUser = Depends(require_admin)) -> dict:
    if reindex.job_status().get("status") == "running":
        raise KBError("Espere a reindexação terminar para trocar o provedor.")
    return await app_settings.reset_embeddings(f"dash:{admin.username}")


@settings_router.get("/reindex")
async def reindex_status(_admin: DashUser = Depends(require_admin)) -> dict:
    return reindex.job_status()


@settings_router.post("/reindex")
async def reindex_start(admin: DashUser = Depends(require_admin)) -> dict:
    if issue := embeddings_issue():
        raise KBError(f"Configure os embeddings antes de reindexar ({issue}).")
    return reindex.start_job(f"dash:{admin.username}")
