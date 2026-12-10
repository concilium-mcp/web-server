"""Importação de páginas contra um Notion e um Confluence falsos (httpx.MockTransport)."""

import asyncio
import json

import httpx
import pytest

from mcp_rag_api import db
from mcp_rag_api.config import get_settings
from mcp_rag_api.core import dash_auth, documents, page_import, remote_api
from mcp_rag_api.main import app
from mcp_rag_api.security import DEV_PRINCIPAL as ADMIN
from mcp_rag_api.security import KBError

COLLECTION = "paginas-importadas"


def _uid(n: int) -> str:
    return f"{n:08d}-0000-0000-0000-{n:012d}"


def _page(n: int, title: str, parent: dict, edited: str = "t1") -> dict:
    return {
        "id": _uid(n),
        "url": f"https://www.notion.so/{_uid(n).replace('-', '')}",
        "last_edited_time": edited,
        "parent": parent,
        "properties": {"Nome": {"type": "title", "title": [{"plain_text": title}]}},
    }


class Notion:
    def __init__(self) -> None:
        self.pages = [
            _page(1, "Empresa", {"type": "workspace", "workspace": True}),
            _page(2, "Férias", {"type": "block_id", "block_id": _uid(50)}),
            _page(3, "Site novo", {"type": "data_source_id", "data_source_id": _uid(60)}),
            _page(4, "Rascunho", {"type": "page_id", "page_id": _uid(1)}),
            _page(5, "Rascunho", {"type": "page_id", "page_id": _uid(1)}),
            _page(6, "Vazia", {"type": "page_id", "page_id": _uid(1)}),
        ]
        self.text = {
            1: f'Veja <mention url="https://www.notion.so/{_uid(2).replace("-", "")}">Férias</mention>'
            f' e <mention url="https://www.notion.so/{_uid(4).replace("-", "")}">Rascunho</mention>',
            2: "Trinta dias.",
            3: "Detalhes do site.",
            4: "um",
            5: "dois",
            6: "",
        }
        self.calls: list[str] = []
        self.fail: list[int] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if request.headers.get("authorization") != "Bearer ntn_certo":
            return httpx.Response(401, json={"message": "segredo ecoado ntn_errado"})
        if self.fail:
            return httpx.Response(self.fail.pop(), headers={"retry-after": "1"})
        if path == "/v1/users/me":
            return httpx.Response(200, json={"name": "bot", "bot": {"workspace_name": "Acme"}})
        if path == "/v1/search":
            body = json.loads(request.content)
            if body["filter"]["value"] == "data_source":
                source = {
                    "id": _uid(60),
                    "title": [{"plain_text": "Projetos/2026"}],
                    "database_parent": {"type": "page_id", "page_id": _uid(1)},
                }
                return httpx.Response(200, json={"results": [source], "has_more": False})
            start = int(body.get("start_cursor") or 0)
            more = start + 4 < len(self.pages)
            data = {"results": self.pages[start : start + 4], "has_more": more, "next_cursor": str(start + 4)}
            return httpx.Response(200, json=data)
        if path == f"/v1/blocks/{_uid(50).replace('-', '')}":
            return httpx.Response(200, json={"parent": {"type": "page_id", "page_id": _uid(1)}})
        number = int(path.split("/")[3][:8])
        if path.endswith("/markdown"):
            return httpx.Response(200, json={"markdown": self.text[number], "unknown_block_ids": []})
        props = self.pages[number - 1]["properties"] | {"Status": {"type": "status", "status": {"name": "Em curso"}}}
        return httpx.Response(200, json={"properties": props})


class Confluence:
    def __init__(self) -> None:
        self.version = 1

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.url.host == "acme.atlassian.net" and request.headers["authorization"].startswith("Basic ")
        if path == "/wiki/api/v2/spaces":
            return httpx.Response(200, json={"results": [{"id": "9", "key": "RH", "name": "RH", "homepageId": "1"}]})
        if path == "/wiki/api/v2/spaces/9/pages":
            if request.url.params.get("cursor") != "c2":
                home = {"id": "1", "title": "Início", "parentId": None, "version": {"number": 1}, "_links": {}}
                # o "next" aponta para fora de propósito: só o cursor pode ser usado
                links = {"next": "https://malicioso.exemplo.com/wiki/api/v2/spaces/9/pages?cursor=c2"}
                return httpx.Response(200, json={"results": [home], "_links": links})
            page = {"id": "2", "title": "Folgas", "parentId": "7", "parentType": "folder"}
            page |= {"version": {"number": self.version}, "_links": {"webui": "/spaces/RH/pages/2/Folgas"}}
            return httpx.Response(200, json={"results": [page]})
        if path == "/wiki/api/v2/folders/7":
            return httpx.Response(200, json={"title": "Regras", "parentId": "1", "parentType": "page"})
        link = '<p><ac:link><ri:page ri:content-title="Folgas" /></ac:link></p>'
        body = {"1": link, "2": f"<p>Versão {self.version}</p>"}[path.rsplit("/", 1)[-1]]
        return httpx.Response(200, json={"body": {"storage": {"value": body}}})


@pytest.fixture
async def base(monkeypatch):
    monkeypatch.setattr(get_settings(), "integrations_encryption_key", "k" * 40)
    await documents.create_collection(ADMIN, COLLECTION)
    await db.pool().execute("DELETE FROM integrations")
    await db.pool().execute("DELETE FROM documents WHERE source IN ('notion', 'confluence')")
    yield lambda service: monkeypatch.setattr(remote_api, "_transport", httpx.MockTransport(service))
    await db.pool().execute("DELETE FROM integrations")
    await db.pool().execute("DELETE FROM documents WHERE source IN ('notion', 'confluence')")


async def _import(iid: str, spaces: list[str] | None = None) -> dict[str, bool]:
    plan = await page_import.plan_import(ADMIN, iid, COLLECTION, spaces or [])
    return {f"{page.folder}/{page.title}": await page_import.import_page(ADMIN, plan, page) for page in plan.pages}


async def _doc(external_id: str) -> dict:
    row = await db.pool().fetchrow("SELECT * FROM documents WHERE external_id = $1", external_id)
    return dict(row)


def _ext(n: int) -> str:
    return "notion:" + _uid(n).replace("-", "")


async def test_notion_import_folders_links_and_properties(base):
    service = Notion()
    base(service)
    out = await page_import.connect(ADMIN, "notion", token=" ntn_certo ")
    assert out["label"] == "Acme" and "ntn_certo" not in json.dumps(out, default=str)
    service.fail = [529, 429]
    assert await _import(out["id"]) == {
        "Notion/Empresa": True,
        "Notion/Empresa/Férias": True,
        "Notion/Empresa/Projetos-2026/Site novo": True,
        "Notion/Empresa/Rascunho": True,
        "Notion/Empresa/Vazia": False,
    }
    home = await _doc(_ext(1))
    # título repetido não vira [[link]]: poderia abrir a página errada
    assert home["content"].startswith("Veja [[Férias]] e [Rascunho](https://www.notion.so/")
    assert (await _doc(_ext(3)))["content"] == "- **Status:** Em curso\n\nDetalhes do site."


async def test_reimport_updates_only_what_changed(base):
    service = Notion()
    base(service)
    iid = (await page_import.connect(ADMIN, "notion", token="ntn_certo"))["id"]
    await _import(iid)
    service.calls.clear()
    assert not any((await _import(iid)).values())
    # nada mudou: só a página vazia (que não virou nota) é lida de novo
    assert len([c for c in service.calls if c.endswith("/markdown")]) == 1

    service.pages[1]["last_edited_time"] = service.pages[3]["last_edited_time"] = "t2"
    service.text[2], service.text[4] = "Vinte dias.", "mudou lá"
    mine = await _doc(_ext(4))
    await documents.update_document(ADMIN, str(mine["id"]), "ajuste", content="mudou aqui")
    await documents.archive_document(ADMIN, str((await _doc(_ext(5)))["id"]), "não quero")
    service.pages[4]["last_edited_time"] = "t2"
    plan = await page_import.plan_import(ADMIN, iid, COLLECTION, [])
    assert await page_import.import_page(ADMIN, plan, plan.pages[1]) is True
    with pytest.raises(KBError, match="dois lados"):
        await page_import.import_page(ADMIN, plan, plan.pages[3])
    assert await page_import.import_page(ADMIN, plan, plan.pages[4]) is False
    assert (await _doc(_ext(2)))["content"] == "Vinte dias."
    assert (await _doc(_ext(4)))["content"] == "mudou aqui"


async def test_bad_credentials_and_sites(base):
    base(Notion())
    with pytest.raises(KBError) as e:
        await page_import.connect(ADMIN, "notion", token="ntn_errado")
    assert "ntn_errado" not in str(e.value)
    for site in ("evil.com", "acme.atlassian.net.evil.com", "127.0.0.1", "a@b", "https://evil.com/acme.atlassian.net"):
        with pytest.raises(KBError, match="site da Atlassian"):
            await page_import.connect(ADMIN, "confluence", token="x", site=site, email="a@acme.com")
    assert (
        remote_api.site_host("https://Acme.atlassian.net/wiki/home")
        == remote_api.site_host("acme")
        == "acme.atlassian.net"
    )


async def test_confluence_import(base):
    service = Confluence()
    base(service)
    out = await page_import.connect(ADMIN, "confluence", token="tk", site="acme", email="a@acme.com")
    assert await page_import.spaces(ADMIN, out["id"]) == [{"id": "9", "key": "RH", "name": "RH"}]
    with pytest.raises(KBError, match="pelo menos um"):
        await _import(out["id"])
    assert await _import(out["id"], ["9"]) == {"RH/Início": True, "RH/Regras/Folgas": True}
    doc = await _doc("confluence:2")
    assert doc["metadata"]["url"] == "https://acme.atlassian.net/wiki/spaces/RH/pages/2/Folgas"
    assert (await _doc("confluence:1"))["content"] == "[[Folgas]]"
    saved = await db.pool().fetchval("SELECT settings FROM integrations")
    assert saved == {"collection": COLLECTION, "spaces": ["9"], "links": []}
    service.version = 2
    assert await _import(out["id"], ["9"]) == {"RH/Início": False, "RH/Regras/Folgas": True}
    assert (await _doc("confluence:2"))["content"] == "Versão 2"


async def test_dash_job_and_permissions(base):
    base(Notion())
    await db.pool().execute("DELETE FROM dash_users WHERE username IN ('pag-admin', 'pag-editor')")
    for role in ("admin", "editor"):
        await dash_auth.create_user(f"pag-{role}", "senha-forte-123", role)
    transport = httpx.ASGITransport(app=app)
    headers = {"X-Requested-With": "fetch"}
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as c:
        await c.post("/dash/api/auth/login", json={"username": "pag-editor", "password": "senha-forte-123"})
        assert (await c.post("/dash/api/integrations/pages/notion", json={"token": "ntn_certo"})).status_code == 403
    async with httpx.AsyncClient(transport=transport, base_url="http://test", headers=headers) as c:
        await c.post("/dash/api/auth/login", json={"username": "pag-admin", "password": "senha-forte-123"})
        iid = (await c.post("/dash/api/integrations/pages/notion", json={"token": "ntn_certo"})).json()["id"]
        bad = await c.post(f"/dash/api/integrations/{iid}/import", json={"collection": "não existe"})
        assert bad.status_code == 400
        job = (await c.post(f"/dash/api/integrations/{iid}/import", json={"collection": COLLECTION})).json()
        for _ in range(200):
            snap = (await c.get(f"/dash/api/import/{job['job_id']}")).json()
            if snap["status"] != "running":
                break
            await asyncio.sleep(0.05)
        assert (snap["status"], snap["notes"], snap["skipped"], snap["errors"]) == ("done", 5, 1, [])
