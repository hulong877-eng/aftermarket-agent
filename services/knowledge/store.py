"""知识库存储：Postgres 元数据 + Chroma 向量（单 collection，tenant 过滤）。"""
from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import text

from shared.config import get_settings
from shared.db import tenant_session

from .chunking import chunk_text
from .embeddings import encode

COLLECTION = "kb_chunks"
_client = None


def _chroma():
    import chromadb

    global _client
    if _client is None:
        url = get_settings().chroma_url.removeprefix("http://")
        host, _, port = url.partition(":")
        _client = chromadb.HttpClient(host=host, port=int(port or 8000))
    return _client


def collection():
    return _chroma().get_or_create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})


def _ingest_sync(tenant_id: str, doc_id: str, title: str, source: str, content: str) -> int:
    chunks = chunk_text(content)
    if not chunks:
        return 0
    vecs = encode(chunks)
    ids = [f"{doc_id}:{i}" for i in range(len(chunks))]
    metas = [
        {"tenant_id": tenant_id, "document_id": doc_id, "source": source,
         "title": title, "seq": i}
        for i in range(len(chunks))
    ]
    collection().add(ids=ids, embeddings=vecs, documents=chunks, metadatas=metas)
    return len(chunks)


async def ingest(tenant_id: str, title: str, source: str, content: str) -> dict:
    doc_id = str(uuid.uuid4())
    async with tenant_session(tenant_id) as db:
        await db.execute(
            text(
                "INSERT INTO documents (id, tenant_id, title, source, status) "
                "VALUES (:id, :t, :ti, :s, 'PENDING')"
            ),
            {"id": doc_id, "t": tenant_id, "ti": title, "s": source},
        )
        await db.commit()

    try:
        n = await asyncio.to_thread(_ingest_sync, tenant_id, doc_id, title, source, content)
    except Exception as e:  # noqa: BLE001
        async with tenant_session(tenant_id) as db:
            await db.execute(text("UPDATE documents SET status='FAILED' WHERE id=:id"), {"id": doc_id})
            await db.commit()
        raise RuntimeError(f"向量写入失败: {e}") from e

    async with tenant_session(tenant_id) as db:
        for i in range(n):
            await db.execute(
                text(
                    "INSERT INTO chunks (document_id, tenant_id, seq, content, vector_id) "
                    "VALUES (:d, :t, :s, :c, :v)"
                ),
                {"d": doc_id, "t": tenant_id, "s": i, "c": "", "v": f"{doc_id}:{i}"},
            )
        await db.execute(text("UPDATE documents SET status='READY' WHERE id=:id"), {"id": doc_id})
        await db.commit()
    return {"job_id": doc_id, "document_id": doc_id, "status": "READY", "chunks": n}


def _search_sync(tenant_id: str, query: str, top_k: int) -> list[dict]:
    vec = encode([query])[0]
    res = collection().query(
        query_embeddings=[vec],
        n_results=top_k,
        where={"tenant_id": tenant_id},
        include=["documents", "metadatas", "distances"],
    )
    out = []
    for i, doc in enumerate(res.get("documents", [[]])[0]):
        meta = res["metadatas"][0][i]
        dist = res["distances"][0][i]
        out.append(
            {
                "chunk_id": res["ids"][0][i],
                "document_id": meta.get("document_id", ""),
                "source": meta.get("source", ""),
                "title": meta.get("title", ""),
                "content": doc,
                "score": round(1.0 - float(dist), 4),
            }
        )
    return out


def search(tenant_id: str, query: str, top_k: int = 3) -> list[dict]:
    """同步检索：embedding/Chroma 是 CPU 阻塞，调用方必须 to_thread。"""
    return _search_sync(tenant_id, query, top_k)


async def list_documents(tenant_id: str, limit: int = 50) -> list[dict]:
    async with tenant_session(tenant_id) as db:
        rows = (
            await db.execute(
                text(
                    "SELECT id, title, source, status, created_at FROM documents "
                    "WHERE tenant_id = :t ORDER BY created_at DESC LIMIT :l"
                ),
                {"t": tenant_id, "l": limit},
            )
        ).mappings().all()
    return [dict(r) for r in rows]


async def delete_document(tenant_id: str, doc_id: str) -> None:
    await asyncio.to_thread(collection().delete, where={"$and": [{"document_id": doc_id}, {"tenant_id": tenant_id}]})
    async with tenant_session(tenant_id) as db:
        await db.execute(
            text("UPDATE documents SET status='DELETED' WHERE id=:id AND tenant_id=:t"),
            {"id": doc_id, "t": tenant_id},
        )
        await db.commit()
