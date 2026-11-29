"""写入演示数据：1 个租户、3 个账号（消费者/客服/主管）、5 个订单、3 条物流。幂等。"""
from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import text

from shared.auth import hash_password
from shared.db import session_factory

TENANT_NAME = "demo-shop"

# email, password, role
USERS = [
    ("demo@example.com", "demo12345", "customer"),        # 消费者：只能聊天、申请
    ("staff@example.com", "staff12345", "agent"),     # 客服：接管、回复
    ("boss@example.com", "boss12345", "supervisor"),  # 主管：审批
    ("admin@example.com", "admin12345", "admin"),     # 管理员：仅本机演练用
]

ORDERS = [
    ("A1001", "DELIVERED", 150.00),
    ("A1002", "SHIPPED", 899.00),
    ("A1003", "PAID", 59.90),
    ("A1004", "DELIVERED", 1999.00),
    ("A1005", "CLOSED", 88.00),
]


async def main() -> None:
    async with session_factory()() as db:
        row = (await db.execute(text("SELECT id FROM tenants WHERE name = :n"), {"n": TENANT_NAME})).first()
        if row:
            tenant_id = str(row[0])
            print(f"tenant exists: {tenant_id}")
        else:
            tenant_id = str(uuid.uuid4())
            await db.execute(
                text("INSERT INTO tenants (id, name) VALUES (:id, :name)"),
                {"id": tenant_id, "name": TENANT_NAME},
            )
            await db.execute(
                text("INSERT INTO tenant_settings (tenant_id) VALUES (:tid) ON CONFLICT DO NOTHING"),
                {"tid": tenant_id},
            )
            print(f"tenant created: {tenant_id}")

        owner_id = None
        for email, password, role in USERS:
            urow = (await db.execute(
                text("SELECT id, role FROM users WHERE tenant_id = :t AND email = :e"),
                {"t": tenant_id, "e": email})).first()
            if urow:
                user_id = str(urow[0])
                if urow[1] != role:
                    await db.execute(
                        text("UPDATE users SET role = :r WHERE id = :id AND tenant_id = :t"),
                        {"r": role, "id": user_id, "t": tenant_id},
                    )
                    print(f"user role fixed: {email} -> {role}")
                else:
                    print(f"user exists: {email} ({role})")
            else:
                user_id = str(uuid.uuid4())
                await db.execute(
                    text("INSERT INTO users (id, tenant_id, email, role) VALUES (:id, :t, :e, :r)"),
                    {"id": user_id, "t": tenant_id, "e": email, "r": role},
                )
                await db.execute(
                    text("INSERT INTO user_credentials (user_id, password_hash) VALUES (:id, :h)"),
                    {"id": user_id, "h": hash_password(password)},
                )
                print(f"user created: {user_id} / {email} / {role}")
            if role == "customer" and owner_id is None:
                owner_id = user_id

        for no, status, amount in ORDERS:
            exists = (await db.execute(
                text("SELECT 1 FROM orders WHERE tenant_id = :t AND order_no = :no"),
                {"t": tenant_id, "no": no})).first()
            if exists:
                continue
            await db.execute(
                text(
                    "INSERT INTO orders (tenant_id, order_no, user_id, status, amount) "
                    "VALUES (:t, :no, :u, :s, :a)"
                ),
                {"t": tenant_id, "no": no, "u": owner_id, "s": status, "a": amount},
            )

        for no, carrier, tracking, status in [
            ("A1001", "SF", "SF1234567890", "DELIVERED"),
            ("A1002", "JD", "JD9876543210", "IN_TRANSIT"),
            ("A1004", "YTO", "YT5555666677", "DELIVERED"),
        ]:
            exists = (await db.execute(
                text("SELECT 1 FROM shipments WHERE tenant_id = :t AND order_no = :no AND tracking_no = :tr"),
                {"t": tenant_id, "no": no, "tr": tracking})).first()
            if exists:
                continue
            await db.execute(
                text(
                    "INSERT INTO shipments (tenant_id, order_no, carrier, tracking_no, status) "
                    "VALUES (:t, :no, :c, :tr, :s)"
                ),
                {"t": tenant_id, "no": no, "c": carrier, "tr": tracking, "s": status},
            )

        await db.commit()
        print("seed done")


if __name__ == "__main__":
    asyncio.run(main())
