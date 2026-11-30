"""把 data/kb 下的文档灌入知识库（需要先 make up + make seed）。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import httpx

BASE = os.environ.get("BASE", "http://127.0.0.1:8080")
KB = Path(__file__).resolve().parent.parent.parent / "data" / "kb"


def main() -> int:
    files = sorted(KB.glob("*.md"))
    if not files:
        print("no docs in data/kb")
        return 1
    with httpx.Client(base_url=BASE, timeout=120) as c:
        r = c.post("/v1/auth/login", json={"email": "demo@example.com", "password": "demo12345"})
        r.raise_for_status()
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        for f in files:
            body = {"title": f.stem, "source": f.name, "text": f.read_text(encoding="utf-8")}
            r = c.post("/v1/knowledge/ingest", json=body, headers=h)
            print(f.name, r.status_code, r.text[:120])
            if r.status_code != 200:
                return 1
        r = c.post("/v1/knowledge/search", json={"query": "七天无理由怎么算", "top_k": 3}, headers=h)
        hits = r.json().get("hits", [])
        print("search hits:", [(h["source"], h["score"]) for h in hits])
        ok = bool(hits) and any("refund" in h["source"] for h in hits)
        print("KB SEED", "PASS" if ok else "FAIL")
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
