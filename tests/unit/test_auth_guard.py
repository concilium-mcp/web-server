"""Trava do KB_AUTH_DISABLED (plan-server-11, 2º relato da Capri Security). Igual no server e no web-server."""

import logging

import httpx
import pytest
from fastapi.routing import APIRoute

from mcp_rag_api import main
from mcp_rag_api.auth_guard import (
    AUTH_DISABLED_HEADER,
    AuthDisabledGuard,
    check_bind_host,
    host_without_port,
    is_loopback,
)
from mcp_rag_api.config import get_settings
from mcp_rag_api.mcp_server import current_principal
from mcp_rag_api.security import DEV_PRINCIPAL


@pytest.mark.parametrize(
    "host", ["127.0.0.1", "127.0.0.9", "localhost", "LOCALHOST", "::1", "[::1]", "::ffff:127.0.0.1"]
)
def test_is_loopback_accepts_local(host):
    assert is_loopback(host)


@pytest.mark.parametrize(
    "host", ["0.0.0.0", "::", "10.0.0.5", "172.18.0.5", "8.8.8.8", "", None, "testserver", "/tmp/kb.sock", 123]
)
def test_is_loopback_rejects_everything_else_without_raising(host):
    assert not is_loopback(host)


@pytest.mark.parametrize(
    ("raw", "host"),
    [("127.0.0.1:8000", "127.0.0.1"), ("localhost", "localhost"), ("[::1]:8000", "[::1]"), ("[::1]", "[::1]")],
)
def test_host_without_port(raw, host):
    assert host_without_port(raw) == host


@pytest.mark.parametrize("bind", ["", "0.0.0.0", "::", "10.0.0.5", "203.0.113.7"])
def test_boot_refuses_auth_disabled_outside_loopback(monkeypatch, bind):
    monkeypatch.setenv("KB_BIND_HOST", bind)
    with pytest.raises(RuntimeError, match="KB_AUTH_DISABLED"):
        check_bind_host(True)


@pytest.mark.parametrize("bind", ["127.0.0.1", "localhost", "::1"])
def test_boot_accepts_loopback(monkeypatch, bind):
    monkeypatch.setenv("KB_BIND_HOST", bind)
    check_bind_host(True)


def test_boot_ignores_bind_when_auth_enabled(monkeypatch):
    monkeypatch.delenv("KB_BIND_HOST", raising=False)
    check_bind_host(False)


def test_boot_reads_bind_host_only_from_process_env(monkeypatch, tmp_path):
    # um KB_BIND_HOST esquecido no .env não conta: só o ambiente do processo
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("KB_BIND_HOST=127.0.0.1\n")
    monkeypatch.delenv("KB_BIND_HOST", raising=False)
    with pytest.raises(RuntimeError):
        check_bind_host(True)


# ------------------------------------------------------------------ guard por requisição (ASGI)


async def _inner(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": [(b"content-type", b"text/plain")]})
    await send({"type": "http.response.body", "body": b"ok"})


async def _call(guard, server=("127.0.0.1", 8000), headers=None, scope_type="http"):
    if headers is None:
        headers = {"host": "127.0.0.1:8000"}
    raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    scope = {"type": scope_type, "method": "GET", "path": "/", "headers": raw, "server": server}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await guard(scope, receive, send)
    start = next(m for m in sent if m["type"] == "http.response.start")
    return start["status"], {k.decode().lower(): v.decode() for k, v in start["headers"]}


ON = AuthDisabledGuard(_inner, auth_disabled=lambda: True)
OFF = AuthDisabledGuard(_inner, auth_disabled=lambda: False)


async def test_guard_passes_local_request_and_marks_it():
    status, headers = await _call(ON)
    assert status == 200 and headers["x-auth-disabled"] == "true"


@pytest.mark.parametrize(
    "server", [("172.18.0.5", 8000), ("0.0.0.0", 8000), None, ["testserver", 80], ("/tmp/kb.sock", None)]
)
async def test_guard_refuses_non_loopback_socket(server):
    status, headers = await _call(ON, server=server)
    assert status == 403 and headers["x-auth-disabled"] == "true"


async def test_guard_accepts_list_server_from_testclient():
    status, _ = await _call(ON, server=["127.0.0.1", 8000])
    assert status == 200


async def test_forwarded_for_does_not_fake_the_socket():
    status, _ = await _call(
        ON, server=("172.18.0.5", 8000), headers={"host": "127.0.0.1", "x-forwarded-for": "127.0.0.1"}
    )
    assert status == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "evil.com"},
        {},  # sem Host
        {"host": "127.0.0.1:8000", "origin": "https://evil.com"},
        {"host": "127.0.0.1:8000", "origin": "null"},
        {"host": "127.0.0.1:8000", "sec-fetch-site": "cross-site"},
    ],
)
async def test_guard_refuses_browser_attacks(headers):
    status, _ = await _call(ON, headers=headers)
    assert status == 403


@pytest.mark.parametrize(
    "headers",
    [
        {"host": "localhost:8000", "origin": "http://localhost:3000"},
        {"host": "127.0.0.1:8000", "sec-fetch-site": "same-origin"},
    ],
)
async def test_guard_accepts_local_browser(headers):
    status, _ = await _call(ON, headers=headers)
    assert status == 200


async def test_guard_accepts_ipv6_loopback():
    status, _ = await _call(ON, server=("::1", 8000), headers={"host": "[::1]:8000"})
    assert status == 200


async def test_guard_does_nothing_with_auth_enabled():
    status, headers = await _call(OFF, server=("172.18.0.5", 8000), headers={"host": "evil.com"})
    assert status == 200 and "x-auth-disabled" not in headers


async def test_guard_lets_lifespan_through():
    calls = []

    async def inner(scope, receive, send):
        calls.append(scope["type"])

    await AuthDisabledGuard(inner, auth_disabled=lambda: True)({"type": "lifespan"}, None, None)
    assert calls == ["lifespan"]


# ------------------------------------------------------------------ app real


@pytest.fixture
def auth_disabled(monkeypatch):
    monkeypatch.setenv("KB_AUTH_DISABLED", "true")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "fake")
    monkeypatch.setenv("KB_API_KEY", "")  # vazio no ambiente vence um KB_API_KEY do .env local
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _client(base_url: str) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url=base_url)


async def test_app_marks_responses_and_refuses_non_local(auth_disabled):
    async with _client("http://127.0.0.1") as client:
        resp = await client.get("/rota-que-nao-existe")
        assert resp.headers[AUTH_DISABLED_HEADER] == "true"
        assert resp.status_code != 403
    async with _client("http://testserver") as client:  # host/socket que não é loopback
        assert (await client.get("/rota-que-nao-existe")).status_code == 403
        assert (await client.post("/mcp", json={})).status_code == 403  # o /mcp também passa pelo guard


async def test_app_has_no_header_with_auth_enabled(monkeypatch):
    monkeypatch.setenv("KB_AUTH_DISABLED", "false")
    get_settings.cache_clear()
    try:
        async with _client("http://testserver") as client:
            resp = await client.get("/rota-que-nao-existe")
        assert AUTH_DISABLED_HEADER not in resp.headers and resp.status_code != 403
    finally:
        get_settings.cache_clear()


async def test_unhandled_500_keeps_the_header(auth_disabled):
    async def boom():
        raise RuntimeError("falha de teste")

    route = APIRoute("/__teste-500", boom, methods=["GET"])
    main.app.router.routes.insert(0, route)
    try:
        async with _client("http://127.0.0.1") as client:
            resp = await client.get("/__teste-500")
        assert resp.status_code == 500 and resp.headers[AUTH_DISABLED_HEADER] == "true"
    finally:
        main.app.router.routes.remove(route)


async def test_boot_banner_is_critical(auth_disabled, monkeypatch, caplog):
    monkeypatch.setattr(logging.getLogger("mcp_rag_api"), "propagate", True)
    with caplog.at_level(logging.CRITICAL, logger="mcp_rag_api"):
        main._log_boot_summary()
    assert any(r.levelno == logging.CRITICAL and "AUTENTICAÇÃO DESLIGADA" in r.getMessage() for r in caplog.records)


class _StdioContext:
    @property
    def request_context(self):
        raise ValueError("fora de um request")


async def test_stdio_still_uses_dev_principal(auth_disabled):
    # stdio não abre porta nem passa pelo guard: continua igual
    assert await current_principal(_StdioContext()) is DEV_PRINCIPAL
