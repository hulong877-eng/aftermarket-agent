"""gRPC 冒烟测试：验证 3 个方法、metadata 透传、deadline 生效。

这是 ADR-0002 的"4 天止损"起点的最小验证：
能跑通 → 继续接入；跑不通 → 按 ADR 回退 HTTP。
"""
import asyncio
import sys
from pathlib import Path

import grpc
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from shared.proto import knowledge_pb2 as pb  # noqa: E402
from shared.proto import knowledge_pb2_grpc as pbg  # noqa: E402


class FakeKnowledge(pbg.KnowledgeServiceServicer):
    def __init__(self):
        self.seen_tenants = []

    @staticmethod
    def _tenant(context):
        md = dict(context.invocation_metadata())
        return md.get("x-tenant-id", "")

    async def Search(self, request, context):
        self.seen_tenants.append(self._tenant(context))
        return pb.SearchResponse(
            chunks=[
                pb.Chunk(chunk_id="c1", document_id="d1", source="refund-policy.md",
                         content="七天无理由从签收次日起算。", score=0.92),
            ],
            trace_id="trace-1",
        )

    async def Ingest(self, request, context):
        self.seen_tenants.append(self._tenant(context))
        return pb.IngestResponse(job_id="job-1", status="ACCEPTED")

    async def Health(self, request, context):
        return pb.HealthResponse(status="SERVING", version="0.1.0")


class SlowKnowledge(pbg.KnowledgeServiceServicer):
    async def Search(self, request, context):
        await asyncio.sleep(0.5)
        return pb.SearchResponse()

    async def Ingest(self, request, context):
        return pb.IngestResponse()

    async def Health(self, request, context):
        return pb.HealthResponse()


async def start(servicer):
    server = grpc.aio.server()
    pbg.add_KnowledgeServiceServicer_to_server(servicer, server)
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    return server, port


def test_three_methods_and_metadata():
    async def scenario():
        servicer = FakeKnowledge()
        server, port = await start(servicer)
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = pbg.KnowledgeServiceStub(channel)
            md = (("x-tenant-id", "tenant-a"), ("x-trace-id", "tr-1"))

            health = await stub.Health(pb.HealthRequest(), timeout=3)
            assert health.status == "SERVING"

            resp = await stub.Search(pb.SearchRequest(tenant_id="", query="七天无理由", top_k=3),
                                     metadata=md, timeout=3)
            assert resp.chunks[0].source == "refund-policy.md"
            assert resp.trace_id == "trace-1"

            ing = await stub.Ingest(pb.IngestRequest(title="政策", source="a.md",
                                                     content=b"hello", mime_type="text/markdown"),
                                    metadata=md, timeout=30)
            assert ing.status == "ACCEPTED" and ing.job_id

        assert servicer.seen_tenants == ["tenant-a", "tenant-a"]
        await server.stop(None)

    asyncio.run(scenario())


def test_deadline_is_enforced():
    async def scenario():
        server, port = await start(SlowKnowledge())
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            stub = pbg.KnowledgeServiceStub(channel)
            with pytest.raises(grpc.aio.AioRpcError) as ei:
                await stub.Search(pb.SearchRequest(query="慢查询"), timeout=0.1)
            assert ei.value.code() == grpc.StatusCode.DEADLINE_EXCEEDED
        await server.stop(None)

    asyncio.run(scenario())
