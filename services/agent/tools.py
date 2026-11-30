"""Agent 工具：schema + 执行。所有调用都走进程内 service，带租户隔离与熔断。"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from services.knowledge.service import search as search_policy_store
from services.order import service as order_service
from services.ticket import service as ticket_service
from shared.circuit import knowledge_breaker, order_breaker
from shared.errors import AppError, Code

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


def _tool_error(e: AppError) -> dict:
    if e.code == Code.NOT_FOUND:
        return {"error": "订单不存在" if "订单" in e.message else "工单不存在"}
    if e.code == Code.UPSTREAM_UNAVAILABLE:
        return {"error": e.message, "upstream": True}
    return {"error": e.message}


@guarded("search_policy")
@circuit_guarded(knowledge_breaker)
async def search_policy(tenant_id: str, query: str) -> dict:
    rows = await asyncio.to_thread(search_policy_store, tenant_id, query, 3)
    return {
        "hits": [
            {"source": r["source"], "content": r["content"], "score": round(r["score"], 4)}
            for r in rows
        ]
    }


@guarded("get_order")
@circuit_guarded(order_breaker)
async def get_order(tenant_id: str, order_no: str) -> dict:
    try:
        return await order_service.get_order(tenant_id, order_no)
    except AppError as e:
        return _tool_error(e)


@guarded("get_shipment")
@circuit_guarded(order_breaker)
async def get_shipment(tenant_id: str, order_no: str) -> dict:
    try:
        return await order_service.get_shipment(tenant_id, order_no)
    except AppError as e:
        return {"error": "暂无物流信息"} if e.code == Code.NOT_FOUND else _tool_error(e)


@guarded("get_ticket_status")
async def get_ticket_status(tenant_id: str, ticket_id: str | None = None,
                            order_no: str | None = None) -> dict:
    try:
        if ticket_id:
            return {"ticket": await ticket_service.get_ticket(ticket_id, tenant_id)}
        if order_no:
            items = await ticket_service.list_tickets(tenant_id, order_no=order_no, limit=5)
            return {"tickets": items} if items else {"error": "没有找到该订单的工单"}
    except AppError as e:
        return _tool_error(e)
    return {"error": "需要 ticket_id 或 order_no"}


@guarded("create_ticket")
@circuit_guarded(order_breaker)
async def create_ticket(tenant_id: str, conversation_id: str, order_no: str,
                        type_: str, reason: str) -> dict:
    try:
        return await ticket_service.create_ticket(
            tenant_id, "svc-agent", order_no, type_, reason,
            f"agent:{conversation_id}:{order_no}:{type_}",
        )
    except AppError as e:
        return _tool_error(e)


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
    return f"[{name}] {json.dumps(result, ensure_ascii=False, default=str)[:300]}"
