"""模块边界：禁止跨服务 HTTP URL；禁止跨模块直接 import store。"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN = ("http://agent", "http://order", "http://ticket", "http://knowledge")


def _py_files(*dirs: str):
    for d in dirs:
        yield from (ROOT / d).rglob("*.py")


def test_no_internal_http_urls():
    hits = []
    for path in _py_files("services", "worker"):
        text = path.read_text(encoding="utf-8")
        hits += [f"{path.relative_to(ROOT)}: {bad}" for bad in FORBIDDEN if bad in text]
    assert not hits, "发现模块间 HTTP URL:\n" + "\n".join(hits)


def test_no_cross_module_store_imports():
    hits = []
    for path in _py_files("services"):
        rel = path.relative_to(ROOT / "services")
        current = rel.parts[0]
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            module = node.module or ""
            parts = module.split(".")
            if len(parts) >= 3 and parts[0] == "services" and parts[2] == "store":
                if parts[1] != current:
                    hits.append(f"{rel}: from {module}")
    assert not hits, "跨模块直接 import store:\n" + "\n".join(hits)
