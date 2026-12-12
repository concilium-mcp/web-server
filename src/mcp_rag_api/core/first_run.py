"""Primeira execução (plan-web-43): criar o primeiro admin pelo navegador, no assistente /setup.

Enquanto não existe nenhum usuário na dash, o boot gera um código de instalação e o imprime no log.
Só quem tem esse código (quem tem acesso ao servidor) cria o admin: quem achar o endereço antes do
dono não vira admin. O código vive só na memória do processo e muda a cada boot.
"""

import secrets

import asyncpg

from ..config import get_settings
from ..db import audit, pool
from ..logging_config import get_logger
from ..security import KBError
from . import dash_auth

logger = get_logger()

# advisory lock da criação do primeiro admin: duas abas enviando juntas não criam dois admins
_FIRST_ADMIN_LOCK_ID = 727_475
_token: str | None = None


def setup_token() -> str:
    global _token
    if _token is None:
        _token = secrets.token_urlsafe(24)
    return _token


async def _has_users(conn: asyncpg.Connection | asyncpg.Pool) -> bool:
    return bool(await conn.fetchval("SELECT EXISTS (SELECT 1 FROM dash_users)"))


async def needs_admin() -> bool:
    return not await _has_users(pool())


def setup_url() -> str:
    # o código vai no fragmento (#): não sai do navegador, então não cai em log de proxy
    return f"{get_settings().public_url.rstrip('/')}/setup#token={setup_token()}"


async def announce() -> None:
    """No boot: sem nenhum usuário, imprime o endereço do assistente com o código."""
    if await needs_admin():
        logger.warning("Primeiro acesso: abra %s", setup_url())
        logger.warning(
            "Código de instalação: %s (se abrir o servidor por outro endereço, use /setup nele e cole o código)",
            setup_token(),
        )


async def create_first_admin(token: str, username: str, password: str) -> dict:
    if not secrets.compare_digest(token.strip().encode(), setup_token().encode()):
        logger.warning("setup: código de instalação inválido")
        raise KBError("Código de instalação inválido. Ele aparece no log do servidor (docker compose logs api).")
    async with pool().acquire() as conn:
        await conn.execute("SELECT pg_advisory_lock($1)", _FIRST_ADMIN_LOCK_ID)
        try:
            if await _has_users(conn):
                raise KBError("O servidor já tem um administrador: entre pela tela de login.")
            user = await dash_auth.create_user(username, password, "admin")
            await audit(conn, f"dash:{user['username']}", "dash.setup.admin_created", user["username"])
        finally:
            await conn.execute("SELECT pg_advisory_unlock($1)", _FIRST_ADMIN_LOCK_ID)
    logger.info("setup: primeiro admin criado (username=%s)", user["username"])
    return user
