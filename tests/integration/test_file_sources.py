"""Importação de arquivos contra Google Drive, OneDrive, Dropbox e Figma falsos (httpx.MockTransport)."""

import base64
import json
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from mcp_rag_api import db
from mcp_rag_api.config import get_settings
from mcp_rag_api.core import documents, file_sources, page_import, remote_api
from mcp_rag_api.security import DEV_PRINCIPAL as ADMIN
from mcp_rag_api.security import KBError

COLLECTION = "arquivos-importados"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
GOOGLE_KEY = json.dumps(
    {"client_email": "kb@proj.iam.gserviceaccount.com", "private_key": PEM, "token_uri": "https://evil"}
)
FOLDER = "1AbCdEfGhIjKlMn"
DRIVE_LINK = f"https://drive.google.com/drive/u/0/folders/{FOLDER}?usp=sharing"
SP_LINK = (
    "https://acme.sharepoint.com/sites/RH/Documentos%20Compartilhados/Forms/AllItems.aspx"
    "?id=%2Fsites%2FRH%2FDocumentos%20Compartilhados%2FPol%C3%ADticas&viewid=1"
)


def ok(data: dict) -> httpx.Response:
    return httpx.Response(200, json=data)


class Drive:
    def __init__(self) -> None:
        self.edited = "t1"
        self.logins = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, query = request.url.path, request.url.params
        if request.url.host == "oauth2.googleapis.com":
            self.logins += 1
            body, _, signature = parse_qs(request.content.decode())["assertion"][0].rpartition(".")
            raw = base64.urlsafe_b64decode(signature + "==")
            KEY.public_key().verify(raw, body.encode(), padding.PKCS1v15(), hashes.SHA256())
            claims = json.loads(base64.urlsafe_b64decode(body.split(".")[1] + "=="))
            assert claims["scope"].endswith("/drive.readonly") and claims["aud"] == str(request.url)
            return ok({"access_token": "curto", "expires_in": 3600})
        assert request.url.host == "www.googleapis.com" and request.headers["authorization"] == "Bearer curto"
        path = path.removeprefix("/drive/v3/files")
        doc = "application/vnd.google-apps.document"
        if path == f"/{FOLDER}":
            return ok({"id": FOLDER, "name": "Processos", "mimeType": "application/vnd.google-apps.folder"})
        if path == "" and "q" not in query:
            return ok({"files": []})
        if path == "" and "sub" in query["q"]:
            return ok({"files": [{"id": "f3", "name": "Leia.md", "mimeType": "text/markdown", "modifiedTime": "t1"}]})
        if path == "":
            sub = {"id": "sub", "name": "Vendas/2026", "mimeType": "application/vnd.google-apps.folder"}
            file = {
                "id": "f1",
                "name": "Onboarding",
                "mimeType": doc,
                "modifiedTime": self.edited,
                "webViewLink": "https://g/1",
            }
            image = {"id": "f2", "name": "logo.png", "mimeType": "image/png", "modifiedTime": "t1"}
            if not query.get("pageToken"):
                return ok({"files": [sub, image], "nextPageToken": "p2"})
            return ok({"files": [file]})
        if path == "/f1/export":
            assert query["mimeType"] == "text/markdown"
            text = f"# Passos {self.edited}\n\n![][image1]\n\n[image1]: <data:image/png;base64,AAAA>\n"
            return httpx.Response(200, content=text.encode())
        assert path == "/f3" and query["alt"] == "media"
        return httpx.Response(200, content=b"Como vender")


class Graph:
    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if host == "login.microsoftonline.com":
            assert path == "/acme.com/oauth2/v2.0/token"
            form = parse_qs(request.content.decode())
            if form["client_secret"] != ["certo"]:
                return httpx.Response(401, json={"error": "invalid_client", "error_description": "segredo errado-123"})
            return ok({"access_token": "ms", "expires_in": 3599})
        if host == "acme.sharepoint.com":
            assert "authorization" not in request.headers  # o token não vai junto no redirecionamento
            return httpx.Response(200, content=b"Vinte e cinco dias.")
        assert host == "graph.microsoft.com" and request.headers["authorization"] == "Bearer ms"
        path = path.removeprefix("/v1.0")
        if path == "/sites/acme.sharepoint.com:/sites/RH":
            return ok({"id": "acme,1,2"})
        if path == "/sites/acme,1,2/drives":
            site = "https://acme.sharepoint.com/sites/RH"
            return ok({"value": [
                {"id": "b!0", "name": "Documentos", "webUrl": f"{site}/Documentos"},
                {"id": "b!1", "name": "Compartilhados", "webUrl": f"{site}/Documentos%20Compartilhados"},
            ]})  # fmt: skip
        if path == "/drives/b!1/root:/Políticas":
            return ok({"id": "R", "name": "Políticas", "folder": {}})
        if path == "/drives/b!1/items/R/children":
            if request.url.params.get("$skiptoken") != "s2":
                folder = {"id": "S", "name": "Férias", "folder": {}}
                return ok({"value": [folder], "@odata.nextLink": "https://evil.example/x?$skiptoken=s2"})
            return ok({"value": [{"id": "Z", "name": "plan.xlsx", "file": {}}]})
        if path == "/drives/b!1/items/S/children":
            return ok({"value": [{"id": "F", "name": "Regras.txt", "file": {}, "cTag": "c1", "webUrl": "https://s/F"}]})
        assert path == "/drives/b!1/items/F/content"
        return httpx.Response(302, headers={"location": "https://acme.sharepoint.com/baixar?x=1"})


class Dropbox:
    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if path == "/oauth2/token":
            form = parse_qs(request.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                assert form["code"] == ["cod"]
                return ok({"access_token": "a", "refresh_token": "renova"})
            assert form["refresh_token"] == ["renova"]
            return ok({"access_token": "db", "expires_in": 14400})
        assert request.headers["authorization"] == "Bearer db"
        if host == "content.dropboxapi.com":
            arg = json.loads(request.headers["dropbox-api-arg"])
            assert path.rsplit("/", 1)[-1] == {"id:1": "download", "id:2": "export"}[arg["path"]]
            return httpx.Response(200, content=b"Contrato" if arg["path"] == "id:1" else b"# Ata")
        body = json.loads(request.content)
        if path == "/2/files/list_folder/continue":
            paper = {
                ".tag": "file",
                "id": "id:2",
                "name": "Ata.paper",
                "path_display": "/Clientes/Acme/Ata.paper",
                "rev": "1",
            }
            export = {
                "is_downloadable": False,
                "export_info": {"export_as": "html", "export_options": ["html", "markdown"]},
            }
            return ok({"entries": [paper | export], "has_more": False})
        if body["path"] == "":
            return ok({"entries": [], "has_more": False})
        assert body["path"] == "/Clientes"
        folder = {".tag": "folder", "id": "id:9", "name": "Acme"}
        file = {
            ".tag": "file",
            "id": "id:1",
            "name": "Contrato.txt",
            "path_display": "/Clientes/Contrato.txt",
            "rev": "1",
            "size": 8,
        }
        big = file | {"id": "id:3", "name": "Grande.pdf", "path_display": "/Clientes/Grande.pdf", "size": 10**9}
        return ok({"entries": [folder, file, big], "has_more": True, "cursor": "c"})


def _figma(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    assert request.url.host == "api.figma.com" and request.headers["x-figma-token"] == "figd"
    if path == "/v1/me":
        return ok({"handle": "Ana"})
    if path == "/v1/projects/77/files":
        return ok({"name": "Site", "files": [{"key": "KeyDoArquivo1", "name": "Home", "last_modified": "t1"}]})
    if path == "/v1/files/KeyDoArquivo1/meta":
        return ok({"file": {"name": "Home", "folder_name": "Site", "last_touched_at": "t1"}})
    assert path == "/v1/files/KeyDoArquivo1"
    text = {"type": "TEXT", "characters": "Compre já"}
    hidden = {"type": "FRAME", "visible": False, "children": [{"characters": "oculto"}]}
    hero = {"name": "Hero", "children": [{"children": [text]}, hidden, {"characters": "Frete grátis"}]}
    return ok({"document": {"children": [{"name": "Página 1", "children": [hero, {"name": "x"}]}, {"name": "Vazia"}]}})


@pytest.fixture
async def base(monkeypatch):
    monkeypatch.setattr(get_settings(), "integrations_encryption_key", "k" * 40)
    remote_api._tokens.clear()
    await documents.create_collection(ADMIN, COLLECTION)
    clean = "DELETE FROM documents WHERE source = ANY($1)"
    await db.pool().execute("DELETE FROM integrations")
    await db.pool().execute(clean, list(file_sources.PROVIDERS))
    yield lambda service: monkeypatch.setattr(remote_api, "_transport", httpx.MockTransport(service))
    await db.pool().execute("DELETE FROM integrations")
    await db.pool().execute(clean, list(file_sources.PROVIDERS))


async def _import(iid: str, *links: str) -> dict[str, object]:
    plan = await page_import.plan_import(ADMIN, iid, COLLECTION, [], list(links))
    out: dict[str, object] = {}
    for page in plan.pages:
        try:
            out[f"{page.folder}/{page.title}"] = await page_import.import_page(ADMIN, plan, page)
        except KBError as e:
            out[f"{page.folder}/{page.title}"] = str(e)
    return out


async def _content(external_id: str) -> str:
    return await db.pool().fetchval("SELECT content FROM documents WHERE external_id = $1", external_id)


async def test_google_drive(base):
    service = Drive()
    base(service)
    with pytest.raises(KBError, match="JSON da conta de serviço"):
        await page_import.connect(ADMIN, "google-drive", token="{}")
    out = await page_import.connect(ADMIN, "google-drive", token=GOOGLE_KEY)
    assert out["label"] == "kb@proj.iam.gserviceaccount.com" and "PRIVATE" not in json.dumps(out, default=str)
    expected = {"Processos/Onboarding": True, "Processos/Vendas-2026/Leia": True}
    assert await _import(out["id"], DRIVE_LINK, DRIVE_LINK) == expected
    assert await _content("google-drive:f1") == "# Passos t1"
    assert await _content("google-drive:f3") == "Como vender"
    assert service.logins == 1  # o token de uma hora é reaproveitado
    service.edited = "t2"
    assert await _import(out["id"], DRIVE_LINK) == {"Processos/Onboarding": True, "Processos/Vendas-2026/Leia": False}
    assert await _content("google-drive:f1") == "# Passos t2"
    with pytest.raises(KBError, match="Não reconheci"):
        await _import(out["id"], "https://evil.example/folders/")


async def test_onedrive(base):
    base(Graph())
    data = {"tenant": "acme.com", "client_id": "app"}
    with pytest.raises(KBError, match="invalid_client") as e:
        await page_import.connect(ADMIN, "onedrive", **data, secret="errado-123")
    assert "errado-123" not in str(e.value)
    with pytest.raises(KBError, match="tenant"):
        await page_import.connect(ADMIN, "onedrive", **data | {"tenant": "a/../b"}, secret="certo")
    iid = (await page_import.connect(ADMIN, "onedrive", **data, secret="certo"))["id"]
    assert await _import(iid, SP_LINK) == {"Políticas/Férias/Regras": True}
    assert await _content("onedrive:b!1/F") == "Vinte e cinco dias."
    for bad in (
        "https://acme.sharepoint.com/:f:/s/RH/Abc",
        "https://evil.com/sites/RH",
        "http://acme.sharepoint.com/x",
    ):
        with pytest.raises(KBError, match="Não reconheci"):
            await _import(iid, bad)


async def test_dropbox(base):
    base(Dropbox())
    data = {"client_id": "k", "secret": "s", "token": "cod"}
    iid = (await page_import.connect(ADMIN, "dropbox", **data))["id"]
    assert await _import(iid, "https://www.dropbox.com/home/Clientes") == {
        "Clientes/Contrato": True,
        "Clientes/Grande": "Passa de 25 MB.",
        "Clientes/Acme/Ata": True,
    }
    assert await _content("dropbox:id:2") == "# Ata"
    assert not any(v is True for v in (await _import(iid, "/Clientes/")).values())


async def test_figma(base):
    base(_figma)
    iid = (await page_import.connect(ADMIN, "figma", token="figd"))["id"]
    links = [
        "https://www.figma.com/design/KeyDoArquivo1/Home?node-id=1",
        "https://www.figma.com/files/team/1/project/77/Site",
    ]
    assert await _import(iid, *links) == {"Figma/Site/Home": True}
    assert await _content("figma:KeyDoArquivo1") == "## Página 1\n\n### Hero\n\nCompre já\n\nFrete grátis"
    with pytest.raises(KBError, match="pelo menos um"):
        await _import(iid)
