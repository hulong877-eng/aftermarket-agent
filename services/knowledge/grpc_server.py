"""gRPC 服务：Search / Ingest / Health。"""
from __future__ import annotations

import asyncio
import hmac
import logging

import grpc

from shared.config import get_settings
from shared.proto import knowledge_pb2 as pb
from shared.proto import knowledge_pb2_grpc as pbg

from .store import ingest, search

log = logging.getLogger("knowledge.grpc")


def _tenant(context) -> str:
    md = dict(context.invocation_metadata())
    return md.get("x-tenant-id", "")


async def _check_token(context) -> None:
    md = dict(context.invocation_metadata())
    if not hmac.compare_digest(md.get("x-internal-token", ""), get_settings().internal_token):
        await context.abort(grpc.StatusCode.UNAUTHENTICATED, "invalid internal token")


class Servicer(pbg.KnowledgeServiceServicer):
    async def Search(self, request, context):
        await _check_token(context)
        tenant = _tenant(context) or request.tenant_id
        if not tenant:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "缺少 x-tenant-id")
        rows = await search(tenant, request.query, request.top_k or 4)
        return pb.SearchResponse(
            chunks=[
                pb.Chunk(
                    chunk_id=r["chunk_id"], document_id=r["document_id"],
                    source=r["source"], content=r["content"], score=r["score"],
                )
                for r in rows
            ],
            trace_id=dict(context.invocation_metadata()).get("x-trace-id", ""),
        )

    async def Ingest(self, request, context):
        await _check_token(context)
        tenant = _tenant(context) or request.tenant_id
        if not tenant:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "缺少 x-tenant-id")
        try:
            text = request.content.decode("utf-8", errors="ignore")
            result = await ingest(tenant, request.title, request.source, text)
        except Exception as e:  # noqa: BLE001
            await context.abort(grpc.StatusCode.UNAVAILABLE, str(e))
        return pb.IngestResponse(job_id=result["job_id"], status="ACCEPTED")

    async def Health(self, request, context):
        return pb.HealthResponse(status="SERVING", version="0.1.0")


async def serve(stop: asyncio.Event) -> None:
    port = get_settings().knowledge_grpc_port
    server = grpc.aio.server()
    pbg.add_KnowledgeServiceServicer_to_server(Servicer(), server)
    server.add_insecure_port(f"[::]:{port}")
    await server.start()
    log.info("knowledge gRPC listening on %s", port)
    await stop.wait()
    await server.stop(grace=2)
