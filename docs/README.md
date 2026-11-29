# 文档索引

| 文档 | 用途 |
|---|---|
| [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) | 概要设计：四层架构、技术选型、服务拆分、通信、部署、SLO |
| [FINAL_DESIGN.md](FINAL_DESIGN.md) | 详细设计：API、DDL、状态迁移、错误码、配置 |
| [METHODOLOGY.md](METHODOLOGY.md) | 可复用方法论：Agent 五铁律、后端六铁律、拆服务判据 |
| [SERVICE_DECOMPOSITION.md](SERVICE_DECOMPOSITION.md) | 拆分依据、数据所有权、实施顺序 |
| [COMMUNICATION.md](COMMUNICATION.md) | 15 条链路的协议/超时/重试/幂等 |
| [AGENT_DESIGN.md](AGENT_DESIGN.md) | Agent 分层、意图、工具、上下文、转人工 |
| [DECISIONS.md](DECISIONS.md) | 22 项缺口的决策记录 |
| [RESOLUTIONS.md](RESOLUTIONS.md) | 设计评审后的裁决（v1.1） |
| [DEMO_SCRIPT.md](DEMO_SCRIPT.md) | 10 分钟演示脚本 |
| [DEPLOY_OS.md](DEPLOY_OS.md) | 宿主系统说明（Windows/WSL vs Linux） |
| [BASELINE.md](BASELINE.md) | 环境与资源基线 |
| [RESUME_BULLETS.md](RESUME_BULLETS.md) | 简历 bullet（数字均来自实测） |
| [adr/](adr/) | ADR-0002 gRPC、ADR-0003 代码组织与锁 |
| [verification/](verification/) | M2–M9 验收记录与实测数据 |
| [archive/](archive/) | 早期方案，已归档 |

## 阅读顺序建议

1. 先看根目录 `README.md` 的架构图与关键设计
2. 再看 `SYSTEM_DESIGN.md` 的拆分与通信
3. 面试前看 `METHODOLOGY.md` 与 `verification/` 的实测数字
4. 需要细节时查 `FINAL_DESIGN.md`
