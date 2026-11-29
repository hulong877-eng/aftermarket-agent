"""Agent 工具：schema + 执行。所有调用都带租户隔离与超时。"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from shared.auth import create_access_token
from shared.circuit import knowledge_breaker, order_breaker

from .tool_guard import circuit_guarded, guarded

TOOL_SPECS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_policy",
            "description": "检索售后政策（退换货、运费、时效、保修）。政策类回答必须引用来源。",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "检索关键词"}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "按订单号查询订单状态与金额",
            "parameters": {
                "type": "object",
                "properties": {"order_no": {"type": "string"}},
                "required": ["order_no"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_shipment",
            "description": "按订单号查询物流信息",
            "parameters": {
                "type": "object",
                "properties": {"order_no": {"type": "string"}},
                "required": ["order_no"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ticket_status",
            "description": "查询退款/退货工单的处理进度（是否通过、是否到账）。ticket_id 与 order_no 至少给一个。",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string", "description": "工单号，优先使用"},
                    "order_no": {"type": "string", "description": "订单号，没有工单号时使用"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "创建售后工单（refund/return/exchange/complaint）。仅在用户确认后调用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_no": {"type": "string"},
                    "type": {"type": "string", "enum": ["refund", "return", "exchange", "complaint"]},
                    "reason": {"type": "string"},
                },
                "required": ["order_no", "type", "reason"],
            },
        },
    },
]


def _order_url() -> str:
    return os.environ.get("ORDER_URL", "http://order:8000")


def _ticket_url() -> str:
    return os.environ.get("TICKET_URL", "http://ticket:8000")


async def _svc_headers(tenant_id: str) -> dict:
    token = create_access_token("svc-agent", tenant_id, "service")
    return {"Authorization": f"Bearer {token}"}


@guarded("search_policy")
@circuit_guarded(knowledge_breaker)
async def search_policy(tenant_id: str, query: str) -> dict:
    import grpc

    from shared.proto import knowledge_pb2 as pb
    from shared.proto import knowledge_pb2_grpc as pbg

    addr = os.environ.get("KNOWLEDGE_GRPC_ADDR", "knowledge:50051")
    async with grpc.aio.insecure_channel(addr) as ch:
        stub = pbg.KnowledgeServiceStub(ch)
        from shared.config import get_settings
        resp = await stub.Search(
            pb.SearchRequest(query=query, top_k=3),
            metadata=(("x-tenant-id", tenant_id),
                      ("x-internal-token", get_settings().internal_token)),
            timeout=3.0,
        )
    return {
        "hits": [
            {"source": c.source, "content": c.content, "score": round(c.score, 4)}
            for c in resp.chunks
        ]
    }


@guarded("get_order")
@circuit_guarded(order_breaker)
async def get_order(tenant_id: str, order_no: str) -> dict:
    async with httpx.AsyncClient(timeout=3) as c:
        r = await c.get(f"{_order_url()}/v1/orders/{order_no}", headers=await _svc_headers(tenant_id))
    if r.status_code == 404:
        return {"error": "订单不存在"}
    if r.status_code >= 500:
        return {"error": f"订单服务错误 {r.status_code}", "upstream": True}
    if r.status_code >= 400:
        return {"error": f"订单服务错误 {r.status_code}"}
    return r.json()


@guarded("get_shipment")
@circuit_guarded(order_breaker)
async def get_shipment(tenant_id: str, order_no: str) -> dict:
    async with httpx.AsyncClient(timeout=3) as c:
        r = await c.get(f"{_order_url()}/v1/shipments/{order_no}", headers=await _svc_headers(tenant_id))
    if r.status_code == 404:
        return {"error": "暂无物流信息"}
    if r.status_code >= 500:
        return {"error": f"物流服务错误 {r.status_code}", "upstream": True}
    if r.status_code >= 400:
        return {"error": f"物流服务错误 {r.status_code}"}
    return r.json()


@guarded("get_ticket_status")
async def get_ticket_status(tenant_id: str, ticket_id: str | None = None,
                            order_no: str | None = None) -> dict:
    headers = await _svc_headers(tenant_id)
    async with httpx.AsyncClient(timeout=3) as c:
        if ticket_id:
            r = await c.get(f"{_ticket_url()}/v1/tickets/{ticket_id}", headers=headers)
            if r.status_code == 404:
                return {"error": "工单不存在"}
            if r.status_code >= 400:
                return {"error": f"工单服务错误 {r.status_code}"}
            return {"ticket": r.json()}
        if order_no:
            r = await c.get(f"{_ticket_url()}/v1/tickets",
                            params={"order_no": order_no, "limit": 5}, headers=headers)
            if r.status_code >= 400:
                return {"error": f"工单服务错误 {r.status_code}"}
            items = r.json().get("items") or []
            if not items:
                return {"error": "没有找到该订单的工单"}
            return {"tickets": items}
    return {"error": "需要 ticket_id 或 order_no"}


@guarded("create_ticket")
@circuit_guarded(order_breaker)
async def create_ticket(tenant_id: str, conversation_id: str, order_no: str, type_: str, reason: str) -> dict:
    headers = {
        **(await _svc_headers(tenant_id)),
        "Idempotency-Key": f"agent:{conversation_id}:{order_no}:{type_}",
    }
    async with httpx.AsyncClient(timeout=5) as c:
        r = await c.post(
            f"{_ticket_url()}/v1/tickets",
            json={"order_no": order_no, "type": type_, "reason": reason},
            headers=headers,
        )
    if r.status_code >= 500:
        return {"error": f"建单失败 {r.status_code}: {r.text[:120]}", "upstream": True}
    if r.status_code >= 400:
        return {"error": f"建单失败 {r.status_code}: {r.text[:120]}"}
    return r.json()


async def execute(name: str, args: dict[str, Any], tenant_id: str, conversation_id: str) -> dict:
    if name == "search_policy":
        return await search_policy(tenant_id, args.get("query", ""))
    if name == "get_order":
        return await get_order(tenant_id, args.get("order_no", ""))
    if name == "get_shipment":
        return await get_shipment(tenant_id, args.get("order_no", ""))
    if name == "get_ticket_status":
        return await get_ticket_status(tenant_id, args.get("ticket_id"), args.get("order_no"))
    if name == "create_ticket":
        return await create_ticket(
            tenant_id, conversation_id, args.get("order_no", ""),
            args.get("type", "refund"), args.get("reason", ""),
        )
    return {"error": f"未知工具 {name}"}


def to_fact_card(name: str, result: dict) -> str:
    """工具结果压缩成一行事实卡，避免把原始 JSON 塞进上下文。"""
    if "error" in result:
        return f"[{name}] 失败：{result['error']}"
    if name == "search_policy":
        hits = result.get("hits") or []
        if not hits:
            return "[政策] 未检索到相关内容"
        top = hits[0]
        return f"[政策] {top['source']}（score {top['score']}）：{top['content'][:120]}"
    if name == "get_order":
        return (
            f"[订单 {result.get('order_no')}] {result.get('status')} · 实付 ¥{result.get('amount')} · "
            f"已退 ¥{result.get('refunded_total', 0)}"
        )
    if name == "get_shipment":
        return f"[物流] {result.get('carrier')} {result.get('tracking_no')} · {result.get('status')}"
    if name == "get_ticket_status":
        ticket = result.get("ticket")
        if ticket:
            return (f"[工单 {ticket.get('id')}] {ticket.get('status')} · ¥{ticket.get('amount')} · "
                    f"{ticket.get('type')}")
        items = result.get("tickets") or []
        return f"[工单] 共 {len(items)} 条，最新 {items[0].get('status') if items else '-'}"
    if name == "create_ticket":
        return f"[工单 {result.get('ticket_id')}] {result.get('status')} · ¥{result.get('amount')}"
    return f"[{name}] {json.dumps(result, ensure_ascii=False)[:160]}"
