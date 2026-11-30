"""knowledge：文档入库与检索（REST 管理接口，进程内函数供 agent 调用）。"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from shared.auth import Principal, require_principal
from shared.errors import AppError, Code

from .service import delete_document, ingest, list_documents, search

router = APIRouter(tags=["knowledge"])


class IngestIn(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=256)
    text: str = Field(min_length=10)


class SearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    top_k: int = Field(default=4, ge=1, le=20)


@router.post("/v1/knowledge/ingest")
async def ingest_doc(body: IngestIn, p: Principal = Depends(require_principal)):
    try:
        result = await ingest(p.tenant_id, body.title, body.source, body.text)
    except RuntimeError as e:
        raise AppError(Code.UPSTREAM_UNAVAILABLE, str(e)) from e
    return result


@router.post("/v1/knowledge/search")
async def search_docs(body: SearchIn, p: Principal = Depends(require_principal)):
    rows = await asyncio.to_thread(search, p.tenant_id, body.query, body.top_k)
    return {"query": body.query, "hits": rows}


@router.get("/v1/knowledge/documents")
async def documents(limit: int = Query(default=50, le=200), p: Principal = Depends(require_principal)):
    return {"items": await list_documents(p.tenant_id, limit)}


@router.delete("/v1/knowledge/documents/{doc_id}")
async def remove_document(doc_id: str, p: Principal = Depends(require_principal)):
    await delete_document(p.tenant_id, doc_id)
    return {"document_id": doc_id, "status": "DELETED"}
