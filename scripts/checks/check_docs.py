"""文档漂移检查：禁止当前文档继续描述旧的微服务/gRPC 拓扑。

扫描 README.md 与 docs/**/*.md；排除 docs/archive/ 与 docs/verification/。
ADR-0002 是历史决策，允许保留 gRPC 字样，但仍检查其他禁用词。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BANNED = (
    "6 个服务",
    "六个服务",
    "14 个容器",
    "13 个容器",
    "gRPC",
    "gateway 服务",
    "chat 服务",
)


def _docs():
    yield ROOT / "README.md"
    for path in (ROOT / "docs").rglob("*.md"):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith("docs/archive/") or rel.startswith("docs/verification/"):
            continue
        yield path


def main() -> int:
    failures: list[str] = []
    for path in _docs():
        rel = path.relative_to(ROOT).as_posix()
        allow_grpc = rel.startswith("docs/adr/0002-")
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for word in BANNED:
                if word == "gRPC" and allow_grpc:
                    continue
                if word in line:
                    failures.append(f'FAIL {rel}:{lineno} 出现 "{word}"')
    if failures:
        print("\n".join(failures))
        return 1
    print("DOCS CHECK PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
