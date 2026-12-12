"""Configurações editáveis pela dashboard (plan-web-43): provedor e modelo de embeddings e as chaves.

O valor salvo aqui (tabela app_settings) vale sobre o .env, que continua sendo o padrão: quem configura
pelo .env não percebe nada até alguém salvar na tela. As chaves dos provedores vão cifradas (AES-GCM,
derivada da INTEGRATIONS_ENCRYPTION_KEY) quando há chave de cifra; sem ela, em texto puro, como o 2FA.
A API nunca devolve uma chave: só se ela está definida e de onde vem.
"""

import base64
import hashlib
import secrets
import time
from typing import Any
from urllib.parse import urlsplit

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from ..config import (
    OVERRIDABLE,
    PROVIDER_KEYS,
    Settings,
    embeddings_issue,
    env_settings,
    get_settings,
    overrides,
    set_overrides,
)
from ..db import audit, pool
from ..logging_config import get_logger
from ..security import KBError
from .embeddings import (
    EmbeddingProviderError,
    EmbeddingsNotConfigured,
    build_provider,
    local_available,
    reset_embedder,
)

logger = get_logger()

SECRET_FIELDS = frozenset({*(field for _, field in PROVIDER_KEYS.values()), "embedding_api_key"})
ENC_PREFIX = "enc:v1:"
# provedores que a tela oferece (o "fake" é só de teste)
UI_PROVIDERS = ("huggingface", "tei", "voyage", "openai", "local")
# modelo que cada provedor usa com o campo vazio (o mesmo dos provedores em core/embeddings.py)
DEFAULT_MODELS = {
    "huggingface": "BAAI/bge-m3",
    "tei": "BAAI/bge-m3",
    "local": "BAAI/bge-m3",
    "voyage": "voyage-3.5",
    "openai": "text-embedding-3-small",
}
# provedores que rodam modelos abertos: o mesmo modelo dá o mesmo vetor em qualquer um deles
OPEN_MODEL_PROVIDERS = frozenset({"huggingface", "tei", "local"})
# texto que o botão Testar transforma em vetor
PROBE_TEXT = "Concilium: teste de embeddings."


# ---------------------------------------------------------------- cifra


def _cipher() -> AESGCM | None:
    key = get_settings().integrations_encryption_key
    if not key or len(key) < 32:
        return None
    return AESGCM(hashlib.sha256(b"concilium-settings-v1\0" + key.encode()).digest())


def _seal(key: str, value: str) -> str:
    cipher = _cipher()
    if key not in SECRET_FIELDS or cipher is None:
        return value
    nonce = secrets.token_bytes(12)
    return ENC_PREFIX + base64.b64encode(nonce + cipher.encrypt(nonce, value.encode(), key.encode())).decode()


def _unseal(key: str, stored: str) -> str | None:
    if not stored.startswith(ENC_PREFIX):
        return stored
    cipher = _cipher()
    if cipher is None:
        logger.error("configurações: %s está cifrada, mas falta INTEGRATIONS_ENCRYPTION_KEY", key)
        return None
    raw = base64.b64decode(stored[len(ENC_PREFIX) :])
    try:
        return cipher.decrypt(raw[:12], raw[12:], key.encode()).decode()
    except InvalidTag:
        logger.error("configurações: não consegui decifrar %s (INTEGRATIONS_ENCRYPTION_KEY mudou?)", key)
        return None


# ---------------------------------------------------------------- carregar e salvar


async def load() -> dict[str, str]:
    """Lê o banco e aplica sobre o .env. Chamado no boot (db.lifespan) e depois de salvar."""
    rows = await pool().fetch("SELECT key, value FROM app_settings WHERE key = ANY($1::text[])", list(OVERRIDABLE))
    values: dict[str, str] = {}
    for row in rows:
        value = _unseal(row["key"], row["value"])
        if value is not None:
            values[row["key"]] = value
    set_overrides(values)
    return values


async def _save(changes: dict[str, str | None], actor: str) -> None:
    """None apaga o valor salvo (volta ao .env)."""
    async with pool().acquire() as conn, conn.transaction():
        for key, value in changes.items():
            if value is None:
                await conn.execute("DELETE FROM app_settings WHERE key = $1", key)
            else:
                await conn.execute(
                    "INSERT INTO app_settings (key, value, updated_by) VALUES ($1, $2, $3) "
                    "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, "
                    "updated_at = now()",
                    key,
                    _seal(key, value),
                    actor,
                )
        # só os nomes: nunca o valor de uma chave
        await audit(conn, actor, "settings.update", "embeddings", fields=sorted(changes))
    await load()


# ---------------------------------------------------------------- embeddings


def _source(field: str) -> str:
    """De onde vem o valor em uso: dashboard (banco), env (.env/ambiente) ou default."""
    if field in overrides():
        return "dashboard"
    env = env_settings()
    return "env" if field in env.model_fields_set and getattr(env, field) else "default"


async def embeddings_view() -> dict[str, Any]:
    s = get_settings()
    documents = await pool().fetchval("SELECT count(*) FROM documents")
    return {
        "provider": s.embedding_provider,
        "model": s.embedding_model,
        "configured": embeddings_issue(s) is None,
        "issue": embeddings_issue(s),
        "sources": {"provider": _source("embedding_provider"), "model": _source("embedding_model")},
        "keys": {
            **{
                provider: {"set": bool(getattr(s, field)), "source": _source(field)}
                for provider, (_, field) in PROVIDER_KEYS.items()
            },
            "tei": {"set": bool(s.embedding_api_key), "source": _source("embedding_api_key")},
        },
        # endereço do servidor próprio (não é segredo; a chave dele nunca volta)
        "api_url": s.embedding_api_url if s.embedding_provider == "tei" else "",
        "providers": [p for p in UI_PROVIDERS if p != "local" or local_available()],
        # servidor próprio de embeddings no .env (EMBEDDING_API_URL): vale para o provedor huggingface
        "custom_api_url": bool(s.embedding_api_url) and s.embedding_provider == "huggingface",
        "saved": bool(overrides()),
        "documents": documents,
    }


def _clean_url(url: str | None) -> str:
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise KBError("Informe o endereço do servidor de embeddings, com http:// ou https:// (ex.: http://embeddings).")
    if parts.username or parts.password:
        raise KBError("Não ponha usuário e senha no endereço: use o campo da chave.")
    return url.rstrip("/")


def candidate(provider: str, api_key: str | None, model: str | None, api_url: str | None = None) -> Settings:
    """As configurações atuais com o que a pessoa escolheu na tela. Chave vazia = a que já está salva."""
    if provider not in UI_PROVIDERS:
        raise KBError(f"Provedor desconhecido: {provider}.")
    if provider == "local" and not local_available():
        raise KBError("O provedor local não está instalado neste servidor (extra 'local').")
    update: dict[str, Any] = {"embedding_provider": provider, "embedding_model": (model or "").strip()}
    if provider == "tei":
        update["embedding_api_url"] = _clean_url(api_url)
        if api_key and api_key.strip():
            update["embedding_api_key"] = api_key.strip()
    elif "embedding_api_url" in overrides():
        # o endereço salvo era do servidor próprio: fora dele vale o do .env (EMBEDDING_API_URL)
        update["embedding_api_url"] = env_settings().embedding_api_url
    if api_key and api_key.strip() and provider in PROVIDER_KEYS:
        update[PROVIDER_KEYS[provider][1]] = api_key.strip()
    return get_settings().model_copy(update=update)


def vector_space(s: Settings) -> tuple[str, str]:
    """Que vetores o provedor produz. Mesmo modelo aberto (bge-m3) no Hugging Face, no servidor próprio
    ou local = mesmos vetores: trocar entre eles não pede reindexação."""
    model = s.embedding_model or DEFAULT_MODELS.get(s.embedding_provider, "")
    family = "open" if s.embedding_provider in OPEN_MODEL_PROVIDERS else s.embedding_provider
    return family, model


def _failure(exc: Exception) -> str:
    """Motivo legível de o teste ter falhado, sem conteúdo de resposta nem chave."""
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in (401, 403):
            return f"O provedor recusou a chave (status {status}): confira se ela está certa e ativa."
        if status == 404:
            return "O provedor não achou o modelo (status 404): confira o nome do modelo."
        return f"O provedor respondeu com erro (status {status}). Tente de novo em instantes."
    if isinstance(exc, EmbeddingProviderError):
        text = str(exc)
        if "status 401" in text or "status 403" in text:
            return "O provedor recusou a chave: confira se ela está certa e ativa."
        return text
    if isinstance(exc, httpx.TransportError):
        return "Não consegui falar com o provedor (rede ou tempo esgotado)."
    if isinstance(exc, ValueError):
        return f"Resposta inesperada do provedor: {exc}"
    return f"O teste falhou ({type(exc).__name__})."


async def test_embeddings(s: Settings) -> dict[str, Any]:
    """Gera um vetor de verdade com o provedor escolhido e confere a dimensão. Não troca o que está em uso."""
    try:
        provider = build_provider(s)
    except EmbeddingsNotConfigured:
        raise KBError("Informe a chave do provedor.") from None
    except RuntimeError as exc:
        raise KBError(str(exc)) from None
    started = time.monotonic()
    try:
        await provider.embed([PROBE_TEXT], "document")
    except Exception as exc:  # qualquer falha do provedor vira mensagem para a tela
        logger.warning(
            "configurações: teste de embeddings falhou (provider=%s, %s)", s.embedding_provider, type(exc).__name__
        )
        raise KBError(_failure(exc)) from None
    finally:
        await provider.aclose()
    return {"ok": True, "provider": s.embedding_provider, "ms": int((time.monotonic() - started) * 1000)}


async def save_embeddings(
    provider: str, api_key: str | None, model: str | None, actor: str, api_url: str | None = None
) -> dict[str, Any]:
    """Testa e salva. Trocar o modelo (ou para um provedor de outros vetores) com documentos na base
    pede reindexação."""
    before = get_settings()
    chosen = candidate(provider, api_key, model, api_url)
    result = await test_embeddings(chosen)
    # modelo vazio também é salvo: senão o EMBEDDING_MODEL do .env (de outro provedor) voltaria a valer
    changes: dict[str, str | None] = {"embedding_provider": provider, "embedding_model": chosen.embedding_model}
    if provider == "tei":
        changes["embedding_api_url"] = chosen.embedding_api_url
        if api_key and api_key.strip():
            changes["embedding_api_key"] = api_key.strip()
    elif "embedding_api_url" in overrides():
        changes["embedding_api_url"] = None
    if provider in PROVIDER_KEYS:
        field = PROVIDER_KEYS[provider][1]
        if api_key and api_key.strip():
            changes[field] = api_key.strip()
    await _save(changes, actor)
    await reset_embedder()
    changed = vector_space(before) != vector_space(chosen)
    documents = await pool().fetchval("SELECT count(*) FROM documents")
    logger.info("configurações: embeddings salvos (provider=%s por %s)", provider, actor)
    # vetores de modelos diferentes não se comparam: com documentos na base, é preciso reindexar
    return {**result, "changed": changed, "needs_reindex": changed and documents > 0}


async def reset_embeddings(actor: str) -> dict[str, Any]:
    """Apaga o que foi salvo pela tela: volta a valer o .env."""
    await _save(dict.fromkeys(OVERRIDABLE), actor)
    await reset_embedder()
    return await embeddings_view()
