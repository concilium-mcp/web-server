"""Pastas do Google Drive, do OneDrive/SharePoint e do Dropbox e arquivos do Figma viram notas. Só leitura.

Aqui ficam a conexão, a listagem e a leitura de cada serviço; a gravação (reimportar sem duplicar, sem sobrescrever
o que foi editado aqui) é a de `page_import`, e a conversão de PDF, Word, Markdown e texto, a de `file_import`.
"""

import asyncio
import json
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from ..security import KBError
from . import file_import
from .remote_api import Api, check_token, dropbox_refresh_token, google_key

if TYPE_CHECKING:
    from .page_import import Page

PROVIDERS = ("google-drive", "onedrive", "dropbox", "figma")
MAX_LINKS = 20
MAX_FILES = 5000
MAX_FOLDERS = 2000
_LIMIT = file_import.MAX_FILE_BYTES
_GOOGLE_DOC = "application/vnd.google-apps.document"
_GOOGLE_SLIDES = "application/vnd.google-apps.presentation"
_GOOGLE_FOLDER = "application/vnd.google-apps.folder"
# o Markdown do Google Docs traz as imagens embutidas em base64
_INLINE_IMAGE = re.compile(r"!\[[^\]]*\]\[image\d+\]|^\[image\d+\]: *<data:[^>]*>[ \t]*$", re.M)


# ---------------------------------------------------------------- conexão


async def connect(provider: str, data: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(credenciais, conta), conferidas com uma chamada de verdade."""
    if provider == "google-drive":
        creds: dict[str, Any] = dict(google_key(data["token"]))
        async with Api(provider, creds) as api:
            await api.req("GET", "/files", params={"pageSize": 1, "fields": "files(id)"})
        return creds, {"name": creds["client_email"]}
    if provider == "figma":
        creds = {"token": check_token(data["token"])}
        async with Api(provider, creds) as api:
            me = await api.req("GET", "/v1/me")
        return creds, {"name": str(me.get("handle") or "Figma")[:120]}
    creds = {"client_id": check_token(data["client_id"]), "secret": check_token(data["secret"])}
    if provider == "dropbox":
        code = check_token(data["token"])
        creds["refresh_token"] = await dropbox_refresh_token(creds["client_id"], creds["secret"], code)
        async with Api(provider, creds) as api:
            await api.req("POST", "/files/list_folder", json={"path": "", "limit": 1})
        return creds, {"name": "Dropbox"}
    tenant = data["tenant"].strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{2,120}", tenant):
        raise KBError("Informe o ID do diretório (tenant).")
    creds["tenant"] = tenant
    async with Api(provider, creds):  # abrir já troca a credencial por um token
        pass
    return creds, {"name": f"OneDrive · {tenant}"}


# ---------------------------------------------------------------- listagem


def _links(provider: str, links: list[str]) -> list[str]:
    out = list(dict.fromkeys(x.strip() for x in links if x.strip()))
    if not out:
        raise KBError("Cole pelo menos um endereço.")
    if len(out) > MAX_LINKS:
        raise KBError(f"São no máximo {MAX_LINKS} endereços por importação.")
    return out


def _bad_link(link: str, hint: str) -> KBError:
    return KBError(f"Não reconheci o endereço '{link[:80]}'. {hint}")


def _supported(name: str) -> bool:
    return name.lower().endswith(tuple(file_import.FILE_TYPES))


def _stem(name: str) -> str:
    return (name.rsplit(".", 1)[0].strip() if _supported(name) else name.strip())[:300] or "Sem título"


class _Found:
    """Arquivos achados, sem repetir (a mesma pasta pode vir por dois endereços)."""

    def __init__(self) -> None:
        self.pages: dict[str, Page] = {}
        self.folders = 0

    def folder(self) -> None:
        self.folders += 1
        if self.folders > MAX_FOLDERS:
            raise KBError(f"São mais de {MAX_FOLDERS} pastas. Escolha uma pasta menor.")

    def add(self, fid: str, name: str, url: str, edited: str, path: list[str], size: int = 0, kind: str = "") -> None:
        from .page_import import Page, folder_name

        folder = "/".join(folder_name(x) for x in path)
        self.pages.setdefault(fid, Page(id=fid, title=_stem(name), url=url, edited=edited, folder=folder))
        self.pages[fid].extra = {"name": name, "kind": kind, "size": size}
        if len(self.pages) > MAX_FILES:
            raise KBError(f"São mais de {MAX_FILES} arquivos. Escolha uma pasta menor.")


async def _drive(api: Api, link: str, found: _Found) -> None:
    match = re.search(r"drive\.google\.com/.*?folders/([\w-]{10,100})", link)
    if not match:
        raise _bad_link(link, "Abra a pasta no Google Drive e copie o endereço do navegador.")
    shared = {"supportsAllDrives": "true"}
    root = await api.req("GET", f"/files/{match[1]}", params=shared | {"fields": "id,name,mimeType"}, missing_ok=True)
    if root.get("mimeType") != _GOOGLE_FOLDER:
        raise KBError(f"Sem acesso à pasta. Compartilhe com {api.creds['client_email']} e tente de novo.")
    queue, seen = [(str(root["id"]), [str(root["name"])])], {str(root["id"])}
    while queue:
        folder, path = queue.pop(0)
        found.folder()
        query = shared | {
            "q": f"'{folder}' in parents and trashed = false",
            "includeItemsFromAllDrives": "true",
            "pageSize": 1000,
            "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,size,webViewLink)",
        }
        while True:
            data = await api.req("GET", "/files", params=query)
            for f in data.get("files") or []:
                kind, name = str(f["mimeType"]), str(f["name"])
                if kind == _GOOGLE_FOLDER:
                    if f["id"] not in seen:
                        seen.add(f["id"])
                        queue.append((str(f["id"]), [*path, name]))
                elif kind in (_GOOGLE_DOC, _GOOGLE_SLIDES) or _supported(name):
                    url, size = str(f.get("webViewLink") or ""), int(f.get("size") or 0)
                    found.add(str(f["id"]), name, url, str(f.get("modifiedTime") or ""), path, size, kind)
            if not data.get("nextPageToken"):
                break
            query["pageToken"] = data["nextPageToken"]


def sharepoint_path(link: str) -> tuple[str, str, str]:
    """Endereço copiado do navegador → (host, caminho do site, caminho completo da pasta)."""
    hint = "Abra a pasta no navegador e copie o endereço da barra, não o link de compartilhar."
    url = urlsplit(link)
    host = (url.hostname or "").lower()
    if url.scheme != "https" or not re.fullmatch(r"[a-z0-9-]+\.sharepoint\.com", host) or "/:" in url.path:
        raise _bad_link(link, hint)
    path = (parse_qs(url.query).get("id") or [unquote(url.path)])[0]
    path = "/" + re.split(r"/(?:Forms|_layouts)/", path)[0].strip("/")
    parts = path.strip("/").split("/")
    if ".." in parts or any(c in path for c in ":?#\\"):
        raise _bad_link(link, hint)
    site = "/".join(parts[:2]) if parts[0] in ("sites", "teams", "personal") and len(parts) > 1 else ""
    return host, site, path


async def _onedrive(api: Api, link: str, found: _Found) -> None:
    host, site, path = sharepoint_path(link)
    where = f"/sites/{host}:/{quote(site)}" if site else f"/sites/{host}"
    site_id = str((await api.req("GET", where, params={"$select": "id"})).get("id") or "")
    drives = (await api.req("GET", f"/sites/{quote(site_id)}/drives", params={"$select": "id,name,webUrl"})).get(
        "value"
    )
    best: tuple[str, str, str] | None = None  # (caminho da biblioteca, id, nome)
    for d in drives or []:
        base = unquote(urlsplit(str(d.get("webUrl") or "")).path).rstrip("/")
        inside = path == base or path.startswith(base + "/")
        if inside and (best is None or len(base) > len(best[0])):
            best = (base, str(d["id"]), str(d.get("name") or "OneDrive"))
    if best is None:
        raise _bad_link(link, "Abra uma pasta de documentos e copie o endereço do navegador.")
    base, drive, library = best
    rest = path[len(base) :].strip("/")
    item = f"/drives/{quote(drive)}/root" + (f":/{quote(rest)}" if rest else "")
    root = await api.req("GET", item, params={"$select": "id,name,folder,root"})
    queue = [(str(root["id"]), [library if not rest else str(root["name"])])]
    while queue:
        folder, trail = queue.pop(0)
        found.folder()
        query = {"$top": "200", "$select": "id,name,size,file,folder,webUrl,cTag,eTag"}
        while True:
            data = await api.req("GET", f"/drives/{quote(drive)}/items/{quote(folder)}/children", params=query)
            for f in data.get("value") or []:
                name = str(f["name"])
                if "folder" in f:
                    queue.append((str(f["id"]), [*trail, name]))
                elif "file" in f and _supported(name):
                    edited = str(f.get("cTag") or f.get("eTag") or "")
                    size = int(f.get("size") or 0)
                    found.add(f"{drive}/{f['id']}", name, str(f.get("webUrl") or ""), edited, trail, size)
            # só o marcador do "next": o endereço continua sendo o nosso
            after = parse_qs(urlsplit(str(data.get("@odata.nextLink") or "")).query).get("$skiptoken")
            if not after:
                break
            query["$skiptoken"] = after[0]


async def _dropbox(api: Api, link: str, found: _Found) -> None:
    if link.startswith("http"):
        url = urlsplit(link)
        if url.hostname not in ("www.dropbox.com", "dropbox.com") or not re.match(r"/home(/|$)", url.path):
            raise _bad_link(link, "Abra a pasta no Dropbox e copie o endereço do navegador.")
        path = unquote(url.path)[len("/home") :]
    else:
        path = "/" + link.strip("/")
    path = path.rstrip("/")
    root = path.rsplit("/", 1)[-1] or "Dropbox"
    data = await api.req("POST", "/files/list_folder", json={"path": path, "recursive": True, "limit": 1000})
    while True:
        for f in data.get("entries") or []:
            if f.get(".tag") != "file":
                continue
            name = str(f["name"])
            export = f.get("export_info") or {}
            paper = "markdown" in (export.get("export_as"), *(export.get("export_options") or []))
            if not paper and (not _supported(name) or f.get("is_downloadable") is False):
                continue
            shown = str(f.get("path_display") or name)
            inner = shown[len(path) :].strip("/").split("/")[:-1]
            address = f"https://www.dropbox.com/home{quote(shown.rsplit('/', 1)[0])}?preview={quote(name)}"
            size, kind = int(f.get("size") or 0), "paper" if paper else ""
            title = name.removesuffix(".paper")
            found.add(str(f["id"]), title, address, str(f.get("rev") or ""), [root, *inner], size, kind)
        if not data.get("has_more"):
            return
        data = await api.req("POST", "/files/list_folder/continue", json={"cursor": data["cursor"]})


async def _figma(api: Api, link: str, found: _Found) -> None:
    url = urlsplit(link)
    if url.hostname in ("www.figma.com", "figma.com"):
        if match := re.match(r"/(?:design|file|board|slides)/([A-Za-z0-9]{10,60})(?:/|$)", url.path):
            meta = (await api.req("GET", f"/v1/files/{match[1]}/meta")).get("file") or {}
            edited, folder = str(meta.get("last_touched_at") or ""), str(meta.get("folder_name") or "")
            path = ["Figma", folder] if folder else ["Figma"]
            found.add(match[1], str(meta.get("name") or "Figma"), _figma_url(match[1]), edited, path)
            return
        if match := re.search(r"/project/(\d{1,30})(?:/|$)", url.path):
            project = await api.req("GET", f"/v1/projects/{match[1]}/files")
            for f in project.get("files") or []:
                path = ["Figma", str(project.get("name") or "Figma")]
                key = str(f["key"])
                found.add(key, str(f["name"]), _figma_url(key), str(f.get("last_modified") or ""), path)
            return
    raise _bad_link(link, "Cole o endereço de um arquivo ou de um projeto do Figma.")


def _figma_url(key: str) -> str:
    return f"https://www.figma.com/design/{key}"


_LIST = {"google-drive": _drive, "onedrive": _onedrive, "dropbox": _dropbox, "figma": _figma}


async def list_pages(api: Api, links: list[str]) -> "list[Page]":
    found = _Found()
    for link in _links(api.provider, links):
        await _LIST[api.provider](api, link, found)
    return list(found.pages.values())


# ---------------------------------------------------------------- conteúdo


def figma_to_markdown(document: dict) -> str:
    """Os textos do arquivo, por página e por quadro (frame), na ordem das camadas."""
    out: list[str] = []
    for page in document.get("children") or []:
        blocks: list[str] = []
        for frame in page.get("children") or []:
            texts: list[str] = []
            stack = [frame]
            while stack:
                node = stack.pop()
                if node.get("visible") is False:
                    continue
                text = str(node.get("characters") or "").strip()
                if text and text not in texts[-1:]:
                    texts.append(text)
                stack.extend(reversed(node.get("children") or []))
            if texts:
                loose = frame.get("characters")  # texto solto na página, sem quadro
                title = "" if loose else f"### {' '.join(str(frame.get('name') or 'Quadro').split())}"
                blocks.append("\n\n".join(filter(None, [title, *texts])))
        if blocks:
            out.append("\n\n".join([f"## {' '.join(str(page.get('name') or 'Página').split())}", *blocks]))
    return "\n\n".join(out)


async def read_page(api: Api, page: "Page") -> str:
    name, kind = page.extra["name"], page.extra["kind"]
    if page.extra["size"] > _LIMIT:
        raise KBError(f"Passa de {_LIMIT // (1024 * 1024)} MB.")
    if api.provider == "figma":
        data = await api.req("GET", f"/v1/files/{page.id}")
        return await asyncio.to_thread(figma_to_markdown, data.get("document") or {})
    if api.provider == "google-drive":
        if kind in (_GOOGLE_DOC, _GOOGLE_SLIDES):
            query = {"mimeType": "text/markdown" if kind == _GOOGLE_DOC else "text/plain"}
            raw = await api.download("GET", f"/files/{page.id}/export", limit=_LIMIT, params=query)
            return _INLINE_IMAGE.sub("", raw.decode("utf-8-sig", errors="replace"))
        query = {"alt": "media", "supportsAllDrives": "true"}
        raw = await api.download("GET", f"/files/{page.id}", limit=_LIMIT, params=query)
    elif api.provider == "onedrive":
        drive, _, item = page.id.partition("/")
        path = f"/drives/{quote(drive)}/items/{quote(item)}/content"
        raw = await api.download("GET", path, limit=_LIMIT, redirect=True)
    else:
        route = "export" if kind == "paper" else "download"
        arg = {"path": page.id} | ({"export_format": "markdown"} if kind == "paper" else {})
        headers = {"Dropbox-API-Arg": json.dumps(arg)}
        url = f"https://content.dropboxapi.com/2/files/{route}"
        raw = await api.download("POST", url, limit=_LIMIT, headers=headers)
        if kind == "paper":
            return raw.decode("utf-8", errors="replace")
    engine, max_ocr_pages = file_import.ocr_options()
    converted = await asyncio.to_thread(file_import.convert_file, name, raw, engine, max_ocr_pages)
    return converted.content
