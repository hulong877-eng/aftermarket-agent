# M3 验收记录：知识库 / embedding / gRPC 检索

日期：2026-11-28

## 验收项与结果

| # | 验收项 | 方法 | 结果 |
|---|---|---|---|
| 1 | 容器内加载中文 embedding | 挂载宿主 HF 缓存，`BAAI/bge-small-zh-v1.5` | 成功（冷启动 4.79s） |
| 2 | 文档入库 | `scripts/setup/seed_kb.py` 灌入 3 篇政策文档 | 3 篇 READY，3 个 chunk |
| 3 | 检索相关性 | 问"退款多久到账" | top1 = `refund-policy.md`，score 0.7078 |
| 4 | REST 与 gRPC 一致 | `pytest（gRPC 已移除）` 对比两边结果 | 来源与分数完全一致 |
| 5 | gRPC Health | `Health` RPC | `SERVING` |
| 6 | 租户隔离 | 用随机 tenant 调 gRPC Search | **0 条命中** |
| 7 | 冷/热延迟 | 重启后首次检索 / 后续检索 | 冷 4.79s（含模型加载），热 23–66ms |

## 资源占用

| 项 | 值 |
|---|---|
| 镜像大小 | 1.91 GB（torch CPU + sentence-transformers + chromadb） |
| knowledge 内存 | 384 MiB（含模型常驻） |
| 全栈内存 | 约 0.6 GB |

## 本阶段修复的真实缺陷

| 缺陷 | 现象 | 根因 | 修复 |
|---|---|---|---|
| Protobuf 版本不兼容 | 启动即 `VersionError: gencode 7.35 > runtime 6.33` | stub 由宿主机 protoc 7 生成，镜像装的是 protobuf 6 | 镜像升到 `protobuf>=7,<8` |
| torch 下载超时 | 构建卡在 `download.pytorch.org` 超时失败 | 官方源在国内不稳定 | 改用阿里云 PyTorch CPU wheel 镜像 |
| 参数名遮蔽 `sqlalchemy.text` | 入库 500：`'str' object is not callable` | `ingest(..., text: str)` 覆盖了导入的 `text()` | 参数改名 `content` |
| HF 缓存路径错位 | 模型找不到，需联网 | 宿主缓存是 `huggingface/hub/models--*`，代码把 `cache_folder` 指到了根目录 | 改用 `HF_HOME=/hf-cache` + 设 `HF_HUB_OFFLINE=1` |

## ADR-0002（gRPC）结论

**通过，不触发回退**：4 天止损期内完成 proto → stub → 服务端 → REST/gRPC 一致性验证，
`Search` 与 `Health` 均在容器网络内跑通，租户隔离有效。后续接入 agent 时可直接复用
`KnowledgeClient`（deadline 3s、metadata 传租户）。

## 仍然存在的简化（M3 范围内）

- 入库是**同步**完成（HTTP 请求内 embed 并写 Chroma），异步 `ingest_jobs` 队列留到 M4
- 单 collection + metadata 过滤；未做按租户分 collection 的演进
- 未接 reranker（缓存里有 `bge-reranker-base`，M6 再评估是否值得）
- 文档更新/删除只做了删除接口，未做"新版本灰度切换"
- gRPC 只在容器网络内，未在模拟公网条件下测 deadline

## 复现命令

```bash
make up
make seed          # 演示租户/订单
make seed-kb       # 灌知识库并检索自检
python pytest（gRPC 已移除）
python scripts/cold_start.py   # 需先 restart knowledge
```
