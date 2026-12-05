"""Trava do KB_AUTH_DISABLED (plan-server-11, 2º relato da Capri Security).

Com a autenticação desligada toda requisição vira admin. Isso só pode existir numa máquina de
desenvolvimento, então há duas camadas:

1. Boot: `check_bind_host` recusa subir se `KB_BIND_HOST` (só do ambiente do processo, nunca do
   `.env`) não for loopback. É o que o operador declara.
2. Requisição: `AuthDisabledGuard` olha o endereço local do socket (`scope["server"]`, que o uvicorn
   tira do `getsockname` e nenhum header muda) e responde 403 se não for loopback. Também exige Host
   local e recusa Origin de fora e `Sec-Fetch-Site: cross-site`, para uma página aberta no navegador
   do dev não falar com o servidor sem auth (CSRF, DNS rebinding).

Este arquivo é idêntico no server e no web-server.
"""

import ipaddress
import os
from collections.abc import Callable
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

AUTH_DISABLED_HEADER = "X-Auth-Disabled"

AUTH_DISABLED_BANNER = (
    "\n"
    "############################################################################\n"
    "#  KB_AUTH_DISABLED=true: AUTENTICAÇÃO DESLIGADA                            #\n"
    "#  Toda requisição é tratada como ADMIN, sem chave.                         #\n"
    "#  Só vale em desenvolvimento, escutando em loopback (127.0.0.1).           #\n"
    "#  Nunca use em produção: desligue a flag no .env.                          #\n"
    "############################################################################"
)


def is_loopback(host: object) -> bool:
    """`localhost` ou IP de loopback (127.0.0.0/8, ::1, ::ffff:127.x). Qualquer outra coisa (nome,
    caminho de unix socket, vazio, None) é False, nunca exceção."""
    if not isinstance(host, str):
        return False
    value = host.strip().lower()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    if value == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return ip.ipv4_mapped.is_loopback
    return ip.is_loopback


def host_without_port(value: str) -> str:
    """Tira a porta do header Host: `127.0.0.1:8000` → `127.0.0.1`, `[::1]:8000` → `[::1]`."""
    value = value.strip()
    if value.startswith("["):
        end = value.find("]")
        return value[: end + 1] if end != -1 else value
    if value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


def check_bind_host(auth_disabled: bool) -> None:
    """Boot: com auth desligada, o processo precisa declarar que escuta em loopback."""
    if not auth_disabled:
        return
    bind_host = os.environ.get("KB_BIND_HOST", "").strip()
    if not is_loopback(bind_host):
        shown = bind_host or "(não definido)"
        raise RuntimeError(
            f"KB_AUTH_DISABLED=true só sobe escutando em loopback; KB_BIND_HOST={shown}. "
            "Use `mcp-rag-api serve` sem --host (escuta em 127.0.0.1) ou defina KB_BIND_HOST=127.0.0.1. "
            "Em produção, desligue KB_AUTH_DISABLED."
        )


def _refusal(scope: Scope) -> str | None:
    server = scope.get("server")
    if not server or not is_loopback(server[0]):  # TestClient manda lista, uvicorn tupla
        return "o servidor não está escutando em loopback"
    headers = Headers(scope=scope)
    if not is_loopback(host_without_port(headers.get("host", ""))):
        return "o header Host não é local"
    origin = headers.get("origin")
    if origin is not None and not is_loopback(urlsplit(origin).hostname or ""):
        return "a requisição veio de uma página de outro endereço (Origin)"
    if headers.get("sec-fetch-site", "").lower() == "cross-site":
        return "a requisição veio de outro site (Sec-Fetch-Site)"
    return None


class AuthDisabledGuard:
    """Com auth desligada: 403 para o que não vem de loopback e header X-Auth-Disabled em toda resposta
    que passa por aqui. Com auth ligada, não faz nada."""

    def __init__(self, app: ASGIApp, auth_disabled: Callable[[], bool]) -> None:
        self.app = app
        self.auth_disabled = auth_disabled

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.auth_disabled():
            await self.app(scope, receive, send)
            return
        reason = _refusal(scope)
        if reason:
            response = JSONResponse(
                {"detail": f"KB_AUTH_DISABLED=true só atende pedidos locais: {reason}."},
                status_code=403,
                headers={AUTH_DISABLED_HEADER: "true"},
            )
            await response(scope, receive, send)
            return

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).append(AUTH_DISABLED_HEADER, "true")
            await send(message)

        await self.app(scope, receive, send_with_header)
