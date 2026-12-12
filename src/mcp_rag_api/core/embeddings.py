"""Provedores de embeddings plugáveis. Todos devolvem vetores de EMBEDDING_DIM dimensões."""

import asyncio
import hashlib
import math
import re
import time
from abc import ABC, abstractmethod
from collections import OrderedDict
from functools import lru_cache
from typing import Any, Literal

import httpx
import numpy as np

from ..config import EMBEDDING_DIM, Settings, embeddings_issue, get_settings
from ..logging_config import get_logger

InputType = Literal["document", "query"]

# Retry de chamadas ao provedor: só para falhas transitórias (429, 5xx, timeout, transporte),
# com backoff exponencial. Falhas definitivas (4xx) não repetem.
MAX_ATTEMPTS = 3
RETRY_BASE_DELAY = 1.0  # segundos; dobra a cada tentativa (1s, 2s)


class EmbeddingProviderError(RuntimeError):
    """Falha de chamada ao provedor de embeddings após esgotar as tentativas de retry."""


class EmbeddingsNotConfigured(RuntimeError):
    """Provedor sem chave (plan-web-43): o servidor sobe assim, mas o que precisa de vetor espera
    um admin escolher o provedor. A REST responde 503; o MCP devolve a mensagem como erro da tool."""

    def __init__(self, issue: str) -> None:
        super().__init__(
            f"Embeddings não configurados ({issue}): um admin precisa escolher o provedor em "
            "Configurações na dashboard (ou no assistente /setup)."
        )


async def _post_with_retry(
    provider: str, client: httpx.AsyncClient, url: str, payload: dict[str, Any]
) -> httpx.Response:
    delay = RETRY_BASE_DELAY
    status = "desconhecido"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        retriable = True
        try:
            resp = await client.post(url, json=payload)
        except httpx.TimeoutException:
            status = "timeout"
        except httpx.TransportError as exc:
            status = f"transporte:{type(exc).__name__}"
        else:
            status = str(resp.status_code)
            if resp.status_code < 400:
                return resp
            retriable = resp.status_code == 429 or resp.status_code >= 500
        if not retriable or attempt == MAX_ATTEMPTS:
            break
        await asyncio.sleep(delay)
        delay *= 2
    # Só provider + status: nunca conteúdo dos textos nem chaves.
    get_logger().warning("embedding: provider=%s falhou (status=%s) após %d tentativa(s)", provider, status, attempt)
    raise EmbeddingProviderError(f"Provedor de embeddings '{provider}' falhou (status {status})")


class EmbeddingProvider(ABC):
    batch_size = 64
    name = "base"

    @abstractmethod
    async def _embed_batch(self, texts: list[str], input_type: InputType) -> list[list[float]]: ...

    async def embed(self, texts: list[str], input_type: InputType = "document") -> list[np.ndarray]:
        out: list[np.ndarray] = []
        for i in range(0, len(texts), self.batch_size):
            vectors = await self._embed_batch(texts[i : i + self.batch_size], input_type)
            for v in vectors:
                arr = np.asarray(v, dtype=np.float32)
                if arr.shape != (EMBEDDING_DIM,):
                    raise ValueError(f"Embedding com dimensão {arr.shape}, esperado ({EMBEDDING_DIM},)")
                out.append(arr)
        return out

    # Consultas repetidas (agentes perguntando de novo, o testador da dash) não voltam ao provedor:
    # no brian-king cada embedding no Hugging Face custa 200–760 ms. Só consultas (textos de
    # documento raramente se repetem); LRU por instância = por provedor/modelo (plan-web-24).
    QUERY_CACHE_SIZE = 512

    async def embed_one(self, text: str, input_type: InputType = "document") -> np.ndarray:
        if input_type != "query":
            return (await self.embed([text], input_type))[0]
        cache: OrderedDict[str, np.ndarray] = self.__dict__.setdefault("_query_cache", OrderedDict())
        key = text.strip()
        hit = cache.get(key)
        if hit is not None:
            cache.move_to_end(key)
            return hit
        vector = (await self.embed([text], input_type))[0]
        vector.setflags(write=False)  # compartilhado entre chamadas: ninguém altera
        cache[key] = vector
        if len(cache) > self.QUERY_CACHE_SIZE:
            cache.popitem(last=False)
        return vector

    async def warmup(self) -> None:
        """Pré-carrega recursos pesados no boot (só LocalProvider tem algo a fazer)."""
        return None

    async def aclose(self) -> None:
        """Fecha recursos alocados (clients httpx). Chamado no shutdown do lifespan."""
        return None


class VoyageProvider(EmbeddingProvider):
    name = "voyage"

    def __init__(self, api_key: str, model: str) -> None:
        if not api_key:
            raise RuntimeError("VOYAGE_API_KEY não configurada")
        self.model = model or "voyage-3.5"
        self.client = httpx.AsyncClient(
            base_url="https://api.voyageai.com/v1",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60,
        )

    async def _embed_batch(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        resp = await _post_with_retry(
            self.name,
            self.client,
            "/embeddings",
            {
                "input": texts,
                "model": self.model,
                "input_type": input_type,
                "output_dimension": EMBEDDING_DIM,
            },
        )
        data = sorted(resp.json()["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in data]

    async def aclose(self) -> None:
        await self.client.aclose()


class OpenAIProvider(EmbeddingProvider):
    name = "openai"

    def __init__(self, api_key: str, model: str) -> None:
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY não configurada")
        self.model = model or "text-embedding-3-small"
        self.client = httpx.AsyncClient(
            base_url="https://api.openai.com/v1",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=60,
        )

    async def _embed_batch(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        resp = await _post_with_retry(
            self.name,
            self.client,
            "/embeddings",
            {"input": texts, "model": self.model, "dimensions": EMBEDDING_DIM},
        )
        data = sorted(resp.json()["data"], key=lambda d: d["index"])
        return [d["embedding"] for d in data]

    async def aclose(self) -> None:
        await self.client.aclose()


class HuggingFaceProvider(EmbeddingProvider):
    """Hugging Face Inference API (pipeline feature-extraction).

    Padrão BAAI/bge-m3: 1024 dims, bom em PT-BR — o mesmo modelo do provider "local", sem baixar ~2 GB.
    Repete em 429/503 (limite de taxa / modelo "acordando" no plano gratuito) e em timeout ou falha de
    rede. Lote pequeno de propósito: no plano gratuito, 32 trechos de ~450 palavras numa chamada só
    passavam dos 120 s e a edição de um documento grande caía inteira.

    Com reserva (EMBEDDING_FALLBACK_URL): a URL principal é um servidor próprio no mesmo formato
    (text-embeddings-inference, `POST {"inputs": [...]}`) e a reserva é usada quando ele falha. A
    principal ganha prazo curto e poucas tentativas, para a busca não esperar minutos por um servidor
    fora do ar, e fica de lado por PRIMARY_COOLDOWN segundos depois de falhar.
    """

    batch_size = 8
    retries = 4
    name = "huggingface"
    PRIMARY_ATTEMPTS = 2
    PRIMARY_TIMEOUT = httpx.Timeout(30, connect=5)
    PRIMARY_COOLDOWN = 60.0

    def __init__(
        self,
        api_key: str,
        model: str,
        api_url: str = "",
        batch_size: int = 0,
        transport: httpx.AsyncBaseTransport | None = None,
        fallback_url: str = "",
        fallback_key: str = "",
        fallback_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise RuntimeError("HF_API_KEY não configurada")
        if fallback_url and not fallback_key:
            raise RuntimeError("EMBEDDING_FALLBACK_URL exige EMBEDDING_FALLBACK_KEY")
        self.model = model or "BAAI/bge-m3"
        self.url = api_url or (
            f"https://router.huggingface.co/hf-inference/models/{self.model}/pipeline/feature-extraction"
        )
        if batch_size:
            self.batch_size = batch_size
        self.client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {api_key}", "X-Wait-For-Model": "true"},
            timeout=self.PRIMARY_TIMEOUT if fallback_url else 120,
            transport=transport,
        )
        self.fallback_url = fallback_url
        self.fallback: httpx.AsyncClient | None = None
        if fallback_url:
            self.fallback = httpx.AsyncClient(
                headers={"Authorization": f"Bearer {fallback_key}", "X-Wait-For-Model": "true"},
                timeout=120,
                transport=fallback_transport,
            )
        self._primary_back_at = 0.0

    async def _post(self, client: httpx.AsyncClient, url: str, texts: list[str], retries: int) -> list[list[float]]:
        for attempt in range(retries):
            try:
                resp = await client.post(url, json={"inputs": texts})
            except httpx.TransportError:  # inclui timeout
                if attempt == retries - 1:
                    raise
                await asyncio.sleep(2**attempt)
                continue
            if resp.status_code in (429, 503) and attempt < retries - 1:
                await asyncio.sleep(2**attempt)
                continue
            resp.raise_for_status()
            break
        vectors = resp.json()
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise ValueError("Resposta inesperada do Hugging Face: esperado um vetor por texto.")
        return vectors

    async def _embed_batch(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        if self.fallback is None:
            return await self._post(self.client, self.url, texts, self.retries)
        if time.monotonic() >= self._primary_back_at:
            try:
                return await self._post(self.client, self.url, texts, self.PRIMARY_ATTEMPTS)
            except (httpx.HTTPError, ValueError) as exc:
                self._primary_back_at = time.monotonic() + self.PRIMARY_COOLDOWN
                # Só o tipo do erro: nunca o conteúdo dos textos nem as chaves.
                get_logger().warning(
                    "embedding: servidor principal falhou (%s); usando a reserva por %d s",
                    type(exc).__name__,
                    int(self.PRIMARY_COOLDOWN),
                )
        return await self._post(self.fallback, self.fallback_url, texts, self.retries)

    async def aclose(self) -> None:
        await self.client.aclose()
        if self.fallback is not None:
            await self.fallback.aclose()


class TEIProvider(HuggingFaceProvider):
    """Servidor próprio de embeddings: text-embeddings-inference (TEI) do Hugging Face, de graça, na
    mesma máquina do Concilium (serviço "embeddings" do compose) ou em outra. Mesmo formato do
    HuggingFaceProvider (`POST /embed {"inputs": [...]}`), com chave opcional: na rede interna do compose
    o servidor roda sem chave. A reserva (EMBEDDING_FALLBACK_URL) vale aqui também."""

    batch_size = 32  # o TEI aceita até --max-client-batch-size (32 no compose de deploy)
    name = "tei"

    def __init__(
        self,
        api_url: str,
        api_key: str = "",
        model: str = "",
        batch_size: int = 0,
        transport: httpx.AsyncBaseTransport | None = None,
        fallback_url: str = "",
        fallback_key: str = "",
    ) -> None:
        super().__init__(
            api_key or "-",
            model,
            tei_embed_url(api_url),
            batch_size,
            transport=transport,
            fallback_url=fallback_url,
            fallback_key=fallback_key,
        )
        if not api_key:
            self.client.headers.pop("Authorization", None)


def tei_embed_url(url: str) -> str:
    """Aceita o endereço do servidor ("http://embeddings") ou a rota completa (".../embed")."""
    url = url.strip().rstrip("/")
    if not url:
        raise RuntimeError("EMBEDDING_API_URL não configurada")
    return url if url.endswith("/embed") else f"{url}/embed"


class LocalProvider(EmbeddingProvider):
    """bge-m3 local (extra 'local', ~2 GB). O modelo carrega na 1ª chamada, fora do event loop."""

    batch_size = 16
    name = "local"

    def __init__(self, model: str) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("Instale o extra 'local': uv sync --extra local") from e
        self._st_cls: Any = SentenceTransformer
        self._model_name = model or "BAAI/bge-m3"
        self.model: Any = None

    async def _load_model(self) -> None:
        if self.model is None:
            self.model = await asyncio.to_thread(self._st_cls, self._model_name)
            get_logger().info("embedding: modelo local '%s' carregado", self._model_name)

    async def warmup(self) -> None:
        await self._load_model()

    async def _embed_batch(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        await self._load_model()
        vectors = await asyncio.to_thread(self.model.encode, texts, normalize_embeddings=True)
        return [v.tolist() for v in vectors]


class FakeProvider(EmbeddingProvider):
    """Determinístico, sem semântica real: bag-of-words com hashing. Só para testes e dev."""

    name = "fake"

    async def _embed_batch(self, texts: list[str], input_type: InputType) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    @staticmethod
    def _vector(text: str) -> list[float]:
        v = [0.0] * EMBEDDING_DIM
        for word in re.findall(r"\w+", text.lower()):
            h = int.from_bytes(hashlib.md5(word.encode()).digest()[:4], "little")
            v[h % EMBEDDING_DIM] += 1.0
        if not any(v):
            v[0] = 1.0
        norm = math.sqrt(sum(x * x for x in v))
        return [x / norm for x in v]


def build_provider(s: Settings) -> EmbeddingProvider:
    """Instancia o provedor descrito por `s`, sem mexer no que está em uso (o teste da tela usa isto)."""
    if issue := embeddings_issue(s):
        raise EmbeddingsNotConfigured(issue)
    match s.embedding_provider:
        case "voyage":
            return VoyageProvider(s.voyage_api_key, s.embedding_model)
        case "openai":
            return OpenAIProvider(s.openai_api_key, s.embedding_model)
        case "huggingface":
            return HuggingFaceProvider(
                s.hf_api_key,
                s.embedding_model,
                s.embedding_api_url,
                s.embedding_batch_size,
                fallback_url=s.embedding_fallback_url,
                fallback_key=s.embedding_fallback_key,
            )
        case "tei":
            return TEIProvider(
                s.embedding_api_url,
                s.embedding_api_key,
                s.embedding_model,
                s.embedding_batch_size,
                fallback_url=s.embedding_fallback_url,
                fallback_key=s.embedding_fallback_key,
            )
        case "local":
            return LocalProvider(s.embedding_model)
        case "fake":
            return FakeProvider()
    raise RuntimeError(f"Provedor de embeddings desconhecido: {s.embedding_provider}")


@lru_cache
def get_embedder() -> EmbeddingProvider:
    return build_provider(get_settings())


def local_available() -> bool:
    """O extra 'local' (sentence-transformers) está instalado? Sem ele a tela não oferece o provedor."""
    import importlib.util

    return importlib.util.find_spec("sentence_transformers") is not None


async def reset_embedder() -> None:
    """Troca de provedor pela tela: o próximo get_embedder() monta o novo a partir das configurações."""
    await close_embedder()


async def close_embedder() -> None:
    """Fecha o embedder em cache (clients httpx) e libera o lru_cache. Chamado no shutdown."""
    if get_embedder.cache_info().currsize:
        await get_embedder().aclose()
        get_embedder.cache_clear()
