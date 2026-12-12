"""Reindexação: recalcula todos os embeddings com o provedor configurado.

Necessária ao trocar EMBEDDING_PROVIDER/EMBEDDING_MODEL — vetores de modelos diferentes não são
comparáveis, então chunks, centroides (grafo) e memórias dos agentes precisam ser refeitos juntos.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ..db import pool
from ..logging_config import get_logger
from .documents import _embed_chunks, _write_chunks
from .embeddings import get_embedder


async def reindex_all(progress=None, on_step: Callable[[int, int], None] | None = None) -> dict:
    """Re-embeda chunks + centroide de todos os documentos (ativos e arquivados) e todas as memórias."""
    docs = await pool().fetch("SELECT id, title, content FROM documents ORDER BY created_at")
    if on_step:
        on_step(0, len(docs))
    for i, doc in enumerate(docs, 1):
        chunks = await _embed_chunks(doc["title"], doc["content"])
        async with pool().acquire() as conn, conn.transaction():
            await _write_chunks(conn, doc["id"], chunks)
        if progress:
            progress(f"documento {i}/{len(docs)}: {doc['title']}")
        if on_step:
            on_step(i, len(docs))

    memories = await pool().fetch("SELECT id, content FROM agent_memories ORDER BY created_at")
    if memories:
        vectors = await get_embedder().embed([m["content"] for m in memories], "document")
        await pool().executemany(
            "UPDATE agent_memories SET embedding = $2 WHERE id = $1",
            [(m["id"], v) for m, v in zip(memories, vectors, strict=True)],
        )
        if progress:
            progress(f"memórias: {len(memories)}")
    return {"documents": len(docs), "memories": len(memories)}


# ---------------------------------------------------------------- reindexação pela tela (plan-web-43)

# Uma por servidor: duas ao mesmo tempo gravariam os mesmos chunks em corrida.
_job: dict[str, Any] = {"status": "idle"}
_task: asyncio.Task | None = None


def job_status() -> dict[str, Any]:
    return dict(_job)


def start_job(actor: str) -> dict[str, Any]:
    """Roda reindex_all em segundo plano; a tela acompanha por job_status()."""
    global _task
    if _job.get("status") == "running":
        return job_status()
    _job.clear()
    _job.update(status="running", done=0, total=None, actor=actor, started_at=datetime.now(UTC).isoformat())

    def step(done: int, total: int) -> None:
        _job.update(done=done, total=total)

    async def run() -> None:
        try:
            result = await reindex_all(on_step=step)
            _job.update(status="done", result=result)
        except Exception as exc:
            get_logger().exception("reindexação pela tela falhou")
            _job.update(status="error", error=str(exc) or type(exc).__name__)
        finally:
            _job["finished_at"] = datetime.now(UTC).isoformat()

    _task = asyncio.create_task(run())
    return job_status()
