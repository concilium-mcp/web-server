"""Páginas do Notion e do Confluence viram notas.

Importar de novo atualiza sem duplicar: a nota guarda de onde veio (external_id) e quando a página mudou lá.
Nota editada aqui depois de importada não é sobrescrita. Página apagada lá não é apagada aqui.
"""

import asyncio
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from ..db import pool
from ..security import KBError, Principal
from . import documents, folders, integrations, page_convert
from .chunking import content_hash, normalize
from .documents import parse_uuid
from .wikilinks import title_key

NOTION_URL = "https://api.notion.com"
NOTION_VERSION = "2026-12-01"
MAX_PAGES = 5000
MAX_UNKNOWN = 100  # pedaços de uma página enorme do Notion buscados à parte
PROVIDERS = ("notion", "confluence")
NAMES = {"notion": "Notion", "confluence": "Confluence"}
# testes trocam o transporte por um serviço falso (httpx.MockTransport)
_transport: httpx.AsyncBaseTransport | None = None


@dataclass
class Page:
    id: str
    title: str
    url: str
    edited: str
    parent: tuple[str, str] | None = None  # (tipo, id)
    folder: str = ""
    in_database: bool = False


@dataclass
class Plan:
    """O que será importado: páginas com a pasta de cada uma e os títulos que viram [[link]]."""

    provider: str
    integration_id: uuid.UUID
    collection: str
    pages: list[Page] = field(default_factory=list)
    links: dict[str, str] = field(default_factory=dict)  # id (Notion), título ou "id:…" (Confluence) → título


# ---------------------------------------------------------------- HTTP


class Api:
    def __init__(self, provider: str, creds: dict[str, Any]) -> None:
        self.provider = provider
        if provider == "notion":
            headers = {"Authorization": f"Bearer {creds['token']}", "Notion-Version": NOTION_VERSION}
            self._http = httpx.AsyncClient(base_url=NOTION_URL, headers=headers, timeout=60, transport=_transport)
            self.pause = 0.34  # limite deles: 180 por minuto
        else:
            self._http = httpx.AsyncClient(
                base_url=f"https://{_site(creds['site'])}",
                auth=(creds["email"], creds["token"]),
                timeout=60,
                transport=_transport,
            )
            self.pause = 0.1

    async def __aenter__(self) -> "Api":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    async def req(self, method: str, path: str, *, missing_ok: bool = False, **kwargs: Any) -> dict:
        name = NAMES[self.provider]
        for attempt in range(5):
            try:
                r = await self._http.request(method, path, **kwargs)
            except httpx.HTTPError:
                if attempt < 2:
                    await asyncio.sleep(1 if _transport is None else 0)
                    continue
                raise KBError(f"Não consegui falar com o {name}. Tente de novo em instantes.") from None
            if r.status_code in (429, 503, 529) and attempt < 4:
                wait = r.headers.get("retry-after", "")
                await asyncio.sleep(min(60, int(wait) if wait.isdigit() else 2**attempt) if _transport is None else 0)
                continue
            if _transport is None:
                await asyncio.sleep(self.pause)
            if missing_ok and r.status_code in (403, 404):
                return {}
            if r.status_code in (401, 403):
                raise KBError(f"O {name} recusou o acesso ({r.status_code}): confira os dados da conexão.")
            if r.status_code == 404:
                raise KBError(f"O {name} não encontrou o endereço pedido (404).")
            if r.status_code >= 300:
                raise KBError(f"O {name} respondeu {r.status_code}.")
            try:
                data = r.json()
            except ValueError:
                raise KBError(f"O {name} respondeu num formato inesperado.") from None
            return data if isinstance(data, dict) else {}
        raise KBError(f"O {name} está limitando as requisições. Tente de novo em instantes.")


def _site(value: str) -> str:
    """ "empresa", "empresa.atlassian.net" ou a URL inteira → host. Só Confluence Cloud: o servidor vai chamar
    esse endereço, então nenhum outro é aceito."""
    host = re.sub(r"^https?://", "", (value or "").strip().lower()).split("/", 1)[0]
    host = host if "." in host else f"{host}.atlassian.net"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}\.atlassian\.net", host):
        raise KBError("Informe o site do Confluence Cloud, como empresa.atlassian.net.")
    return host


# ---------------------------------------------------------------- conexão


async def connect(p: Principal, provider: str, token: str = "", site: str = "", email: str = "") -> dict:
    p.require("admin")
    if provider not in PROVIDERS:
        raise KBError(f"Provedor desconhecido: {provider}.")
    integrations.require_key()
    token = token.strip()
    if not token or not token.isascii() or any(c.isspace() for c in token):
        raise KBError("Cole o token completo, sem espaços.")
    creds: dict[str, Any] = {"token": token}
    if provider == "notion":
        async with Api(provider, creds) as api:
            me = await api.req("GET", "/v1/users/me")
        name = (me.get("bot") or {}).get("workspace_name") or me.get("name") or "Notion"
        return await integrations.save_integration(p, provider, str(name)[:120], creds, {"name": str(name)[:120]})
    creds |= {"site": _site(site), "email": email.strip()}
    if "@" not in creds["email"]:
        raise KBError("Informe o e-mail da conta Atlassian.")
    async with Api(provider, creds) as api:
        found = await api.req("GET", "/wiki/api/v2/spaces", params={"limit": 1})
    if not found.get("results"):
        raise KBError("Conectou, mas esta conta não vê nenhum espaço no Confluence.")
    return await integrations.save_integration(p, provider, creds["site"], creds, {"name": creds["site"]})


async def _open(integration_id: str) -> tuple[uuid.UUID, str, Api]:
    iid = parse_uuid(integration_id, "integration_id")
    creds, row = await integrations.credentials_of(iid)
    if row["provider"] not in PROVIDERS:
        raise KBError("Esta integração não importa páginas.")
    return iid, row["provider"], Api(row["provider"], creds)


async def spaces(p: Principal, integration_id: str) -> list[dict]:
    """Espaços do Confluence, para a pessoa escolher."""
    p.require("write")
    _, provider, api = await _open(integration_id)
    if provider != "confluence":
        raise KBError("Só o Confluence tem espaços.")
    async with api:
        rows = await _confluence_all(api, "/wiki/api/v2/spaces", {"status": "current", "sort": "name"})
    return [{"id": str(s["id"]), "key": s.get("key"), "name": s.get("name") or s.get("key")} for s in rows]


# ---------------------------------------------------------------- listagem


def _folder_name(name: str) -> str:
    return " ".join(name.replace("/", "-").split())[: folders.FOLDER_NAME_MAX].strip() or "Sem título"


def _folder_of(key: tuple[str, str] | None, tree: dict[tuple[str, str], tuple[str, tuple[str, str] | None]]) -> list:
    """Nomes dos pais, de cima para baixo. Pai que não temos (sem acesso) encerra o caminho."""
    names: list[str] = []
    seen: set[tuple[str, str]] = set()
    while key and key in tree and key not in seen:
        seen.add(key)
        name, key = tree[key]
        if name:
            names.insert(0, _folder_name(name))
    return names


def _too_many(total: int) -> None:
    if total > MAX_PAGES:
        raise KBError(f"São mais de {MAX_PAGES} páginas. Compartilhe ou escolha menos e importe em partes.")


def _plain(rich: Any) -> str:
    return "".join(str(t.get("plain_text") or "") for t in rich or [])


def _notion_id(value: str) -> str:
    found = re.findall(r"[0-9a-f]{32}", urlsplit(value).path.replace("-", "").lower())
    return found[-1] if found else ""


def _notion_parent(raw: dict | None) -> tuple[str, str] | None:
    raw = raw or {}
    kind = str(raw.get("type") or "")
    return (kind, _notion_id(str(raw.get(kind) or ""))) if kind.endswith("_id") else None


async def _notion_search(api: Api, kind: str) -> list[dict]:
    rows: list[dict] = []
    cursor = None
    while True:
        body: dict[str, Any] = {"filter": {"property": "object", "value": kind}, "page_size": 100}
        if cursor:
            body["start_cursor"] = cursor
        data = await api.req("POST", "/v1/search", json=body)
        rows += [r for r in data.get("results") or [] if not r.get("in_trash")]
        _too_many(len(rows))
        cursor = data.get("next_cursor")
        if not data.get("has_more") or not cursor:
            return rows


async def _notion_plan(api: Api, plan: Plan) -> None:
    tree: dict[tuple[str, str], tuple[str, tuple[str, str] | None]] = {}
    for raw in await _notion_search(api, "page"):
        props = (raw.get("properties") or {}).values()
        title = next((_plain(v.get("title")) for v in props if v.get("type") == "title"), "")
        parent = _notion_parent(raw.get("parent"))
        page = Page(
            id=_notion_id(str(raw["id"])),
            title=" ".join(title.split())[:300] or "Sem título",
            url=str(raw.get("url") or ""),
            edited=str(raw.get("last_edited_time") or ""),
            parent=parent,
            in_database=bool(parent and parent[0] in ("data_source_id", "database_id")),
        )
        plan.pages.append(page)
        tree[("page_id", page.id)] = (page.title, parent)
    if any(page.in_database for page in plan.pages):
        for raw in await _notion_search(api, "data_source"):
            entry = (_plain(raw.get("title")) or "Base de dados", _notion_parent(raw.get("database_parent")))
            tree[("data_source_id", _notion_id(str(raw["id"])))] = entry
    # página dentro de coluna, toggle etc.: o pai é um bloco, sem nome; sobe até achar a página
    pending = [entry[1] for entry in tree.values()]
    while pending:
        key = pending.pop()
        if key and key[0] == "block_id" and key not in tree:
            block = await api.req("GET", f"/v1/blocks/{key[1]}", missing_ok=True)
            tree[key] = ("", _notion_parent(block.get("parent")))
            pending.append(tree[key][1])
    for page in plan.pages:
        page.folder = "/".join(["Notion", *_folder_of(page.parent, tree)])
    repeated = Counter(title_key(page.title) for page in plan.pages)
    # título repetido: [[link]] poderia abrir a página errada
    plan.links = {page.id: page.title for page in plan.pages if repeated[title_key(page.title)] == 1}


async def _confluence_all(api: Api, path: str, params: dict[str, Any]) -> list[dict]:
    rows: list[dict] = []
    query = {"limit": 250} | params
    while True:
        data = await api.req("GET", path, params=query)
        rows += data.get("results") or []
        _too_many(len(rows))
        # só o cursor do "next": o endereço continua sendo o nosso
        cursor = parse_qs(urlsplit(str((data.get("_links") or {}).get("next") or "")).query).get("cursor")
        if not cursor:
            return rows
        query["cursor"] = cursor[0]


async def _confluence_plan(api: Api, plan: Plan, space_ids: list[str]) -> None:
    if not space_ids:
        raise KBError("Escolha pelo menos um espaço.")
    tree: dict[tuple[str, str], tuple[str, tuple[str, str] | None]] = {}
    known = {str(s["id"]): s for s in await _confluence_all(api, "/wiki/api/v2/spaces", {"status": "current"})}
    for sid in dict.fromkeys(space_ids):
        if sid not in known:
            raise KBError("Espaço não encontrado no Confluence. Abra o painel de novo para atualizar a lista.")
        space = known[sid]
        tree[("space", sid)] = (space.get("name") or space.get("key") or "Confluence", None)
        home = str(space.get("homepageId") or "")
        for raw in await _confluence_all(api, f"/wiki/api/v2/spaces/{sid}/pages", {"status": "current"}):
            pid, parent_id = str(raw["id"]), str(raw.get("parentId") or "")
            parent = (str(raw.get("parentType") or "page"), parent_id) if parent_id else ("space", sid)
            page = Page(
                id=pid,
                title=" ".join(str(raw.get("title") or "").split())[:300] or "Sem título",
                url=f"{api._http.base_url}/wiki{(raw.get('_links') or {}).get('webui') or f'/pages/{pid}'}",
                edited=str((raw.get("version") or {}).get("number") or ""),
                parent=parent,
            )
            plan.pages.append(page)
            _too_many(len(plan.pages))
            # a página inicial é a raiz do espaço: não vira mais um nível de pasta
            tree[("page", pid)] = ("", ("space", sid)) if pid == home else (page.title, parent)
    for key in [page.parent for page in plan.pages]:
        while key and key[0] == "folder" and key not in tree:
            raw = await api.req("GET", f"/wiki/api/v2/folders/{key[1]}", missing_ok=True)
            up = str(raw.get("parentId") or "")
            above = (str(raw.get("parentType") or "page"), up) if up else ("space", str(raw.get("spaceId") or ""))
            tree[key] = (str(raw.get("title") or ""), above)
            key = above
    for page in plan.pages:
        page.folder = "/".join(_folder_of(page.parent, tree))
    repeated = Counter(title_key(page.title) for page in plan.pages)
    unique = [page for page in plan.pages if repeated[title_key(page.title)] == 1]
    plan.links = {page.title: page.title for page in unique} | {f"id:{page.id}": page.title for page in unique}


async def plan_import(p: Principal, integration_id: str, collection: str, space_ids: list[str]) -> Plan:
    """Lista as páginas e as pastas. O conteúdo é buscado depois, página a página."""
    p.require("write")
    p.require_collection(collection)
    if collection not in {c["name"] for c in await documents.list_collections(p)}:
        raise KBError("Escolha a pasta principal de destino.")
    iid, provider, api = await _open(integration_id)
    plan = Plan(provider, iid, collection)
    try:
        async with api:
            await (_notion_plan(api, plan) if provider == "notion" else _confluence_plan(api, plan, space_ids))
    except KBError as e:
        await integrations.mark(iid, str(e))
        raise
    if not plan.pages:
        raise KBError(
            "Nenhuma página encontrada. No Notion, dê acesso às páginas na conexão (Content access)."
            if provider == "notion"
            else "Nenhuma página encontrada nos espaços escolhidos."
        )
    await integrations.mark(iid, None)
    # a escolha volta marcada da próxima vez
    await pool().execute(
        "UPDATE integrations SET settings = $2 WHERE id = $1", iid, {"collection": collection, "spaces": space_ids}
    )
    return plan


# ---------------------------------------------------------------- conteúdo


def _notion_value(prop: dict) -> str:
    kind = str(prop.get("type") or "")
    value = prop.get(kind)
    if value in (None, "", [], False):
        return ""
    if kind == "rich_text":
        return _plain(value)
    if kind in ("select", "status"):
        return str(value.get("name") or "")
    if kind == "multi_select":
        return ", ".join(str(v.get("name") or "") for v in value)
    if kind == "people":
        return ", ".join(str(v["name"]) for v in value if v.get("name"))
    if kind == "checkbox":
        return "sim"
    if kind == "date":
        return " → ".join(str(v) for v in (value.get("start"), value.get("end")) if v)
    if kind in ("number", "url", "email", "phone_number"):
        return str(value)
    if kind == "unique_id":
        return "-".join(str(v) for v in (value.get("prefix"), value.get("number")) if v is not None)
    if kind == "formula" and value.get("type") in ("string", "number"):
        result = value.get(value["type"])
        return "" if result is None else str(result)
    return ""


async def _notion_body(api: Api, plan: Plan, page: Page) -> str:
    def link(url: str, label: str) -> str | None:
        title = (
            plan.links.get(_notion_id(url)) if re.match(r"https?://([\w-]+\.)*notion\.(so|com|site)/", url) else None
        )
        return page_convert.wikilink(title, label) if title else None

    data = await api.req("GET", f"/v1/pages/{page.id}/markdown", params={"markdown_version": "v2"})
    text = str(data.get("markdown") or "")
    # página enorme: os pedaços que faltam vêm à parte (sem acesso a um deles, fica o link para o original)
    for block_id in (data.get("unknown_block_ids") or [])[:MAX_UNKNOWN]:
        part = await api.req(
            "GET", f"/v1/pages/{block_id}/markdown", params={"markdown_version": "v2"}, missing_ok=True
        )
        if part.get("markdown"):
            key = re.escape(str(block_id).replace("-", ""))
            found = str(part["markdown"])
            marker = re.search(rf'<unknown url="[^"]*{key}[^"]*"[^>]*>', text)
            text = text[: marker.start()] + found + text[marker.end() :] if marker else f"{text}\n\n{found}"
    body = page_convert.notion_to_markdown(text, link)
    if page.in_database:
        # item de base de dados: o que importa costuma estar nas propriedades
        props = (await api.req("GET", f"/v1/pages/{page.id}")).get("properties") or {}
        lines = [f"- **{name}:** {' '.join(value.split())}" for name, v in props.items() if (value := _notion_value(v))]
        body = "\n\n".join(filter(None, ("\n".join(lines), body)))
    return body


async def _confluence_body(api: Api, plan: Plan, page: Page) -> str:
    def link(target: str, label: str) -> str | None:
        # link interno traz o título; endereço colado no texto traz o id da página
        pasted = re.match(re.escape(str(api._http.base_url)) + r"/wiki/spaces/[^/]+/pages/(\d+)", target)
        title = plan.links.get(f"id:{pasted[1]}" if pasted else " ".join(target.split()))
        return page_convert.wikilink(title, label) if title else None

    data = await api.req("GET", f"/wiki/api/v2/pages/{page.id}", params={"body-format": "storage"})
    storage = str(((data.get("body") or {}).get("storage") or {}).get("value") or "")
    return await asyncio.to_thread(page_convert.confluence_to_markdown, storage, link)


async def import_page(p: Principal, plan: Plan, page: Page) -> bool:
    """Grava uma página. False: nada a fazer (igual à última importação, vazia ou arquivada aqui)."""
    external_id = f"{plan.provider}:{page.id}"
    current = await pool().fetchrow(
        "SELECT d.id, d.status, d.content_hash, d.metadata FROM documents d "
        "JOIN collections c ON c.id = d.collection_id "
        "WHERE d.external_id = $1 ORDER BY (c.name = $2) DESC, d.updated_at DESC LIMIT 1",
        external_id,
        plan.collection,
    )
    meta = (current["metadata"] or {}) if current else {}
    if current and (current["status"] != "active" or meta.get("remote_version") == page.edited):
        return False
    if current and current["content_hash"] != meta.get("imported_hash"):
        raise KBError("Mudou nos dois lados: mantive a nota como está aqui.")
    _, _, api = await _open(str(plan.integration_id))
    async with api:
        body = await (_notion_body if plan.provider == "notion" else _confluence_body)(api, plan, page)
    body = normalize(body)
    if not body:
        return False
    metadata = {
        "url": page.url,
        "remote_version": page.edited,
        "imported_hash": content_hash(page.title, body),
    }
    note = f"importação do {NAMES[plan.provider]}"
    if current:
        # fica onde está: a pessoa pode ter mudado a nota de pasta
        await documents.update_document(
            p, str(current["id"]), note, content=body, title=page.title, metadata=metadata, source=plan.provider
        )
    else:
        await folders.upsert_document_in_folder(
            p,
            page.folder or None,
            collection=plan.collection,
            external_id=external_id,
            title=page.title,
            content=body,
            metadata=metadata,
            source=plan.provider,
            change_note=note,
        )
    return True
