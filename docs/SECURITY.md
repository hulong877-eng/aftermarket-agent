# 安全说明

## 依赖审计

`make audit` 分两部分：

1. `requirements-core.txt`：完整审计，必须零漏洞。
2. `requirements-knowledge.txt`：审计直接依赖（`--no-deps`，避免 CI 拉 torch 元数据）。

### 已知例外（chromadb 1.5.9）

`chromadb==1.5.9`（当前最新版）存在 4 个上游未修复的 PYSEC 告警：

- PYSEC-2026-311
- PYSEC-2026-3813
- PYSEC-2026-3814
- PYSEC-2026-3815

评估：

- Chroma 只在 Docker 内网提供服务，端口不发布到宿主机/公网；
- 访问方只有 knowledge 服务，且带内部令牌；
- 上游暂无修复版本，因此 `make audit` 显式忽略上述 ID，并在本文件记录。

升级路径：上游发布修复版本后，更新 `requirements-knowledge.txt` 并删除忽略项。
