"""请求级租户上下文：供 RLS 在会话层设置 app.tenant_id。"""
from __future__ import annotations

from contextvars import ContextVar

current_tenant: ContextVar[str | None] = ContextVar("current_tenant", default=None)
