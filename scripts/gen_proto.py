"""生成 gRPC stub。

设计选择：stub 预生成后提交到仓库，而不是在 Docker 镜像里装 protoc。
理由：镜像更小、构建可复现、CI 不需要额外工具链。
改动 proto 后必须重新运行本脚本。

用法：python scripts/gen_proto.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROTO_DIR = ROOT / "proto"
OUT_DIR = ROOT / "shared" / "proto"


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "__init__.py").write_text("", encoding="utf-8")
    cmd = [
        sys.executable, "-m", "grpc_tools.protoc",
        f"-I{PROTO_DIR}",
        f"--python_out={OUT_DIR}",
        f"--grpc_python_out={OUT_DIR}",
        f"--pyi_out={OUT_DIR}",
        str(PROTO_DIR / "knowledge.proto"),
    ]
    print(" ".join(cmd))
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        return result.returncode
    # 生成的文件 import 路径是顶层 `knowledge_pb2`，改成包内相对导入
    grpc_file = OUT_DIR / "knowledge_pb2_grpc.py"
    text = grpc_file.read_text(encoding="utf-8")
    text = text.replace("import knowledge_pb2 as knowledge__pb2",
                        "from . import knowledge_pb2 as knowledge__pb2")
    grpc_file.write_text(text, encoding="utf-8")
    print("stub ->", OUT_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
