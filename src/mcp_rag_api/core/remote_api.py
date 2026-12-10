"""Cliente HTTP das importações (notas e tarefas de outras ferramentas): só leitura, com espera nos limites de uso.

O servidor só chama os endereços fixos daqui e, na Atlassian, <site>.atlassian.net. A única resposta que leva a
outro endereço é o download do OneDrive (a Microsoft redireciona), sempre https e sem mandar o nosso token.
"""

import asyncio
import base64
import hashlib
import json
import re
import time
from dataclasses import replace
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from ..security import KBError, Principal

NOTION_VERSION = "2026-12-01"
NAMES = {
    "notion": "Notion",
    "confluence": "Confluence",
    "linear": "Linear",
    "jira": "Jira",
    "asana": "Asana",
    "clickup": "ClickUp",
    "google-drive": "Google Drive",
    "onedrive": "OneDrive",
    "dropbox": "Dropbox",
    "figma": "Figma",
}
# endereço de cada API e a espera entre chamadas, pelo limite publicado de cada uma (o plano mais baixo)
_BASES: dict[str, tuple[str, float]] = {
    "notion": ("https://api.notion.com", 0.34),
    "linear": ("https://api.linear.app", 0.1),
    "asana": ("https://app.asana.com/api/1.0", 0.4),
    "clickup": ("https://api.clickup.com/api", 0.6),
    "google-drive": ("https://www.googleapis.com/drive/v3", 0.05),
    "onedrive": ("https://graph.microsoft.com/v1.0", 0.05),
    "dropbox": ("https://api.dropboxapi.com/2", 0.05),
    "figma": ("https://api.figma.com", 2.5),
}
MAX_JSON_BYTES = 80 * 1024 * 1024
MAX_WAIT = 60  # segundos de espera por tentativa; limite maior que isso vira erro
# testes trocam o transporte por um serviço falso (httpx.MockTransport)
_transport: httpx.AsyncBaseTransport | None = None
# tokens de curta duração trocados pela credencial: {resumo da credencial: (token, vence em)}
_tokens: dict[str, tuple[str, float]] = {}


def check_token(token: str) -> str:
    token = token.strip()
    if not token or not token.isascii() or any(c.isspace() for c in token):
        raise KBError("Cole o token completo, sem espaços.")
    return token


def bulk_writer(p: Principal, provider: str) -> Principal:
    """Quem grava o que foi importado. Os avisos de saída ignoram estes atores: importar mil páginas não pode
    mandar mil mensagens para o canal do time."""
    return replace(p, actor=f"integration:{provider}")


async def _sleep(seconds: float) -> None:
    if _transport is None:
        await asyncio.sleep(seconds)


class Api:
    def __init__(self, provider: str, creds: dict[str, Any]) -> None:
        self.provider = provider
        self.creds = creds
        headers: dict[str, str] = {}
        auth: tuple[str, str] | None = None
        if provider in ("confluence", "jira"):  # mesmo site, mesmo token
            base, self.pause = f"https://{site_host(creds['site'])}", 0.1
            auth = (creds["email"], creds["token"])
        else:
            base, self.pause = _BASES[provider]
        if provider in ("notion", "asana"):
            headers["Authorization"] = f"Bearer {creds['token']}"
        elif provider in ("linear", "clickup"):  # chave pessoal vai sem "Bearer"
            headers["Authorization"] = creds["token"]
        elif provider == "figma":
            headers["X-Figma-Token"] = creds["token"]
        if provider == "notion":
            headers["Notion-Version"] = NOTION_VERSION
        self._http = httpx.AsyncClient(base_url=base, headers=headers, auth=auth, timeout=60, transport=_transport)

    async def __aenter__(self) -> "Api":
        if self.provider in _EXCHANGE:
            try:
                self._http.headers["Authorization"] = f"Bearer {await self._short_token()}"
            except BaseException:
                await self._http.aclose()
                raise
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    @property
    def base_url(self) -> str:
        return str(self._http.base_url).rstrip("/")

    async def _short_token(self) -> str:
        key = hashlib.sha256(json.dumps([self.provider, self.creds], sort_keys=True).encode()).hexdigest()
        token, expires = _tokens.get(key, ("", 0.0))
        if expires > time.time():
            return token
        url, form = _EXCHANGE[self.provider](self.creds)
        data = await oauth(self._http, self.provider, url, form)
        # uma linha por credencial; as vencidas saem
        for old in [k for k, (_, until) in _tokens.items() if until <= time.time()]:
            del _tokens[old]
        _tokens[key] = (str(data["access_token"]), time.time() + int(data.get("expires_in") or 3600) - 300)
        return _tokens[key][0]

    async def _send(
        self, method: str, path: str, *, missing_ok: bool, limit: int, redirect: bool = False, **kwargs: Any
    ) -> bytes | None:
        name = NAMES[self.provider]
        for attempt in range(5):
            try:
                request = self._http.build_request(method, path, **kwargs)
                r = await self._http.send(request, stream=True, follow_redirects=redirect)
                try:
                    if r.url.scheme != "https":
                        raise KBError(f"O {name} respondeu com um endereço inseguro.")
                    chunks, size = [], 0
                    async for chunk in r.aiter_bytes():
                        size += len(chunk)
                        if size > limit:
                            raise KBError(f"Passa de {limit // (1024 * 1024)} MB.")
                        chunks.append(chunk)
                finally:
                    await r.aclose()
            except httpx.HTTPError:
                if attempt < 2:
                    await _sleep(1)
                    continue
                raise KBError(f"Não consegui falar com o {name}. Tente de novo em instantes.") from None
            if r.status_code in (429, 503, 529) and attempt < 4:
                wait, reset = r.headers.get("retry-after", ""), r.headers.get("x-ratelimit-reset", "")
                seconds = float(2**attempt)
                if wait.isdigit():
                    seconds = int(wait)
                elif self.provider == "clickup" and reset.isdigit():
                    seconds = max(1.0, int(reset) - time.time())
                if seconds > MAX_WAIT * 5:
                    raise KBError(f"O limite de uso do {name} acabou por agora. Tente mais tarde.")
                await _sleep(min(MAX_WAIT, seconds))
                continue
            await _sleep(self.pause)
            if missing_ok and r.status_code in (403, 404):
                return None
            if r.status_code in (401, 403):
                raise KBError(f"O {name} recusou o acesso ({r.status_code}): confira os dados da conexão.")
            if r.status_code == 404:
                raise KBError(f"O {name} não encontrou o endereço pedido (404).")
            if r.status_code >= 300:
                raise KBError(f"O {name} respondeu {r.status_code}.")
            return b"".join(chunks)
        raise KBError(f"O {name} está limitando as requisições. Tente de novo em instantes.")

    async def req(self, method: str, path: str, *, missing_ok: bool = False, **kwargs: Any) -> dict:
        raw = await self._send(method, path, missing_ok=missing_ok, limit=MAX_JSON_BYTES, **kwargs)
        if raw is None:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            raise KBError(f"O {NAMES[self.provider]} respondeu num formato inesperado.") from None
        return data if isinstance(data, dict) else {"items": data if isinstance(data, list) else []}

    async def download(self, method: str, path: str, *, limit: int, redirect: bool = False, **kwargs: Any) -> bytes:
        return await self._send(method, path, missing_ok=False, limit=limit, redirect=redirect, **kwargs) or b""


# ---------------------------------------------------------------- credencial → token de curta duração


async def oauth(http: httpx.AsyncClient, provider: str, url: str, form: dict[str, str]) -> dict:
    name = NAMES[provider]
    try:
        r = await http.post(url, data=form)
        data = r.json()
    except (httpx.HTTPError, ValueError):
        raise KBError(f"Não consegui falar com o {name}. Tente de novo em instantes.") from None
    if r.status_code >= 300 or not isinstance(data, dict) or not data.get("access_token"):
        # só o código do erro (ex.: invalid_grant), nunca o texto: pode repetir a credencial
        code = re.sub(r"[^a-z_]", "", str(data.get("error") if isinstance(data, dict) else ""))[:40]
        raise KBError(f"O {name} recusou os dados da conexão{f' ({code})' if code else ''}.")
    return data


def google_key(raw: str) -> dict[str, str]:
    """Chave JSON da conta de serviço: só o e-mail e a chave privada interessam."""
    try:
        data = json.loads(raw)
        email, key = str(data["client_email"]), str(data["private_key"])
        private = serialization.load_pem_private_key(key.encode(), password=None)
    except (ValueError, KeyError, TypeError):
        raise KBError("Cole o conteúdo inteiro do arquivo JSON da conta de serviço.") from None
    if not isinstance(private, rsa.RSAPrivateKey) or not re.fullmatch(r"[^@\s]+@[^@\s]+", email):
        raise KBError("Cole o conteúdo inteiro do arquivo JSON da conta de serviço.")
    return {"client_email": email, "private_key": key}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _google_exchange(creds: dict[str, Any]) -> tuple[str, dict[str, str]]:
    url, now = "https://oauth2.googleapis.com/token", int(time.time())
    claims = {
        "iss": creds["client_email"],
        "scope": "https://www.googleapis.com/auth/drive.readonly",
        "aud": url,
        "iat": now,
        "exp": now + 3600,
    }
    body = ".".join(_b64(json.dumps(part).encode()) for part in ({"alg": "RS256", "typ": "JWT"}, claims))
    private = serialization.load_pem_private_key(creds["private_key"].encode(), password=None)
    assert isinstance(private, rsa.RSAPrivateKey)
    signed = f"{body}.{_b64(private.sign(body.encode(), padding.PKCS1v15(), hashes.SHA256()))}"
    return url, {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": signed}


def _microsoft_exchange(creds: dict[str, Any]) -> tuple[str, dict[str, str]]:
    return f"https://login.microsoftonline.com/{creds['tenant']}/oauth2/v2.0/token", {
        "grant_type": "client_credentials",
        "client_id": creds["client_id"],
        "client_secret": creds["secret"],
        "scope": "https://graph.microsoft.com/.default",
    }


DROPBOX_TOKEN_URL = "https://api.dropboxapi.com/oauth2/token"


def _dropbox_exchange(creds: dict[str, Any]) -> tuple[str, dict[str, str]]:
    return DROPBOX_TOKEN_URL, {
        "grant_type": "refresh_token",
        "refresh_token": creds["refresh_token"],
        "client_id": creds["client_id"],
        "client_secret": creds["secret"],
    }


async def dropbox_refresh_token(client_id: str, secret: str, code: str) -> str:
    """Código de autorização (vale uma vez) → token que renova o acesso."""
    form = {"grant_type": "authorization_code", "code": code, "client_id": client_id, "client_secret": secret}
    async with httpx.AsyncClient(timeout=30, transport=_transport) as http:
        data = await oauth(http, "dropbox", DROPBOX_TOKEN_URL, form)
    if not data.get("refresh_token"):
        raise KBError("O Dropbox não deu acesso permanente. Autorize de novo pelo botão do painel.")
    return str(data["refresh_token"])


_EXCHANGE = {"google-drive": _google_exchange, "onedrive": _microsoft_exchange, "dropbox": _dropbox_exchange}


def site_host(value: str) -> str:
    """ "empresa", "empresa.atlassian.net" ou a URL inteira → host. Só Atlassian Cloud: o servidor vai chamar
    esse endereço, então nenhum outro é aceito."""
    host = re.sub(r"^https?://", "", (value or "").strip().lower()).split("/", 1)[0]
    host = host if "." in host else f"{host}.atlassian.net"
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}\.atlassian\.net", host):
        raise KBError("Informe o site da Atlassian, como empresa.atlassian.net.")
    return host
