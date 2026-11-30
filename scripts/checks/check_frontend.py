"""前端静态检查：关键约束 + 语法之外的回归（不启动浏览器）。

用法：python scripts/checks/check_frontend.py
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
WEB = ROOT / "web"
ok = True


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok
    print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra else ""))
    ok = ok and cond


def text(name: str) -> str:
    return (WEB / name).read_text(encoding="utf-8")


def main() -> int:
    for f in ("common.js", "chat.js", "admin.js", "index.html", "admin.html", "style.css"):
        check(f"存在 {f}", (WEB / f).exists())

    if not ok:
        return 1

    js = {f: text(f) for f in ("common.js", "chat.js", "admin.js")}
    for name, src in js.items():
        check(f"{name} 无 innerHTML 赋值", ".innerHTML" not in src)
        check(f"{name} 无 outerHTML", ".outerHTML" not in src)
        check(f"{name} 无 document.write", "document.write(" not in src)
        check(f"{name} 无 eval", re.search(r"\beval\s*\(", src) is None)

    common = js["common.js"]
    check("命名空间隔离", "am.chat.token" in common and "am.admin.token" in common)
    check("refresh 单飞", "refreshPromise" in common)
    check("退出调用后端", '"/v1/auth/logout"' in common)

    admin_html = text("admin.html")
    check("工作台预填客服账号", "staff@example.com" in admin_html)
    check("工作台不公开 admin 密码", "admin12345" not in admin_html)

    index_html = text("index.html")
    for el in ("loginBtn", "sendBtn", "stopBtn", "handoffBtn", "messages"):
        check(f"聊天页存在 #{el}", f'id="{el}"' in index_html)

    for el in ("ticketRows", "queueRows", "approveBtn", "rejectBtn", "ticketNote"):
        check(f"工作台存在 #{el}", f'id="{el}"' in admin_html)

    chat = js["chat.js"]
    check("发送防重", "state.sending" in chat)
    check("SSE 可停止", "AbortController" in chat)
    check("失败清理气泡", "userWrap.remove()" in chat)

    admin = js["admin.js"]
    check("轮询防重入", "state.polling" in admin)
    check("审批走详情备注", 'decision, note: note || ""' in admin)
    check("claim 检查响应", "claim.ok" in admin)

    print("\nFRONTEND CHECK", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
