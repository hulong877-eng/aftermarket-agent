"""knowledge 对外服务接口：其他模块只允许 import 这里，不直接碰 store。"""
from __future__ import annotations

from .store import delete_document, ingest, list_documents, search

__all__ = ["search", "ingest", "list_documents", "delete_document"]
