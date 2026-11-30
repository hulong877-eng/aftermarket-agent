> **已废弃**：微服务版本的代码组织决策，当前为单进程模块化单体，见 ADR-0006。

# ADR-0003：代码组织（monorepo + 多部署单元）与并发控制策略

- 状态：已采纳
- 日期：2026-11-28
- 关联：`SYSTEM_DESIGN.md` §2、§8；`FINAL_DESIGN.md`

## 一、代码写成一个还是六个？

**结论：一个 git 仓库（monorepo），六个可独立部署的服务包。**

要区分两个概念：

| 概念 | 数量 | 说明 |
|---|---|---|
| 代码仓库 | **1 个** | 单人项目，共享 `shared/`、契约、CI，原子提交 |
| 部署单元（进程/镜像） | **6 个服务 + 1 个 worker** | 微服务的"服务"指的是部署单元，不是仓库 |

### 仓库结构

```
aftermarket-agent/            # 一个 git 仓库
├── shared/                   # 库：config/db/errors/auth/events/obs
├── services/
│   ├── gateway/              # 每个服务：app.py + Dockerfile + requirements
│   ├── chat/
│   ├── agent/
│   ├── ticket/
│   ├── order/
│   └── knowledge/
├── worker/                   # 第 7 个部署单元
├── proto/  db/  deploy/  web/  tests/
```

**规则**

- 每个 `services/<name>/` 自带 `Dockerfile` 与依赖清单；镜像只装该服务 + `shared/`
- 服务之间禁止 import（CI 用 import-linter）
- 契约（proto / OpenAPI）放仓库根，变更走 PR

### 开发模式 vs 生产模式

| 模式 | 形态 | 用途 |
|---|---|---|
| `APP_MODE=all` | 一个进程挂载全部服务路由（模块化单体） | 本地开发、写单测，起一个进程即可 |
| `APP_MODE=gateway` 等 | 每个容器只启一个服务 | Compose / 生产 |

这样既不用开发时起 7 个容器，又保证生产拓扑是真正的多服务。M1–M2 用 all 模式跑通业务，M3 起逐步切到独立进程。

### 为什么不拆成 6 个仓库

- 单人项目，跨仓库的契约同步、版本对齐、CI 配置成本远大于收益
- `shared/` 与 `proto/` 需要原子修改，多仓库必然出现"服务 A 已改、服务 B 未跟上"
- 面试时"monorepo + 独立部署单元"是主流做法（Google/Meta/Uber 皆如此），拆多仓反而要解释为什么

---

## 二、需要分布式锁吗？

**结论：v1 不引入 Redis 分布式锁；并发正确性优先用数据库的原子性与约束。只有"跨实例定时任务互斥"用 Postgres advisory lock。**

### 逐场景判断

| 场景 | 需要分布式锁吗 | 正确做法 |
|---|---|---|
| 防止重复退款 | ❌ | `refunds` 唯一索引 + 幂等键 |
| 防止重复建单 | ❌ | `tickets(tenant_id, idem_key)` 唯一 |
| 两个 worker 抢同一任务 | ❌ | `UPDATE ... WHERE status='QUEUED' RETURNING`（或 `FOR UPDATE SKIP LOCKED`） |
| 同一工单状态被并发推进 | ❌ | 状态机原子更新：`UPDATE ... WHERE status='APPROVED' RETURNING` |
| 同一会话并发发消息 | ❌ | `conversation_states.version` 乐观锁 |
| 配额/限流计数 | ❌ | Redis `INCR` / Lua 原子脚本 |
| **每日对账任务只跑一次** | ✅ | **Postgres advisory lock**（`pg_try_advisory_lock`） |
| 定时清理任务 | ✅ | 同上，或单实例 cron |
| 缓存击穿重建 | 可选 | Redis `SET NX PX`（本地锁足够时优先本地） |

### 为什么不用 Redis 分布式锁

分布式锁的故障模式比唯一约束复杂得多：

1. **锁过期与业务超时**：业务没跑完锁先过期，第二个进程进来 → 并发
2. **误删**：A 的锁过期后被 B 拿到，A 删锁删掉了 B 的 → 必须用唯一 value + Lua 校验
3. **续期**：长任务需要 watchdog，进程崩溃则锁悬挂
4. **网络分区**：Redlock 在分区下无法保证互斥（业界已有定论）

而数据库的原子性（唯一索引、条件更新、`SKIP LOCKED`）在单库场景下**天然正确**，且失败模式简单。

### 如果一定要演示分布式锁

只用在**对账任务互斥**这一处，并且写清三件事：

- `SET lock:recon <uuid> NX PX 600000`
- 释放用 Lua 校验 value，避免误删
- 锁 TTL > 任务最长耗时 × 2；任务内部再用心跳续期
- README 注明：这是演示用，生产更推荐 advisory lock 或调度系统

### 面试怎么讲

> “我尽量避免分布式锁。重复退款用唯一约束，任务领取用 `SKIP LOCKED`，状态迁移用条件更新——这些在单库下天然正确。只有每日对账需要跨实例互斥，我用了 Postgres advisory lock，因为它的失败模式比 Redis 锁简单：连接断开自动释放，不会出现锁悬挂和误删。”

这句话能直接引出“唯一约束 vs 锁”“SKIP LOCKED 原理”“advisory lock 生命周期”三个追问，且都在你射程内。

---

## 三、后果

**正面**

- 一个仓库、一套 CI、契约原子变更
- 开发期一个进程，生产期多进程，切换只靠环境变量
- 并发正确性不依赖外部锁组件，少一类故障

**负面**

- 单仓库需要靠 import-linter 维持边界，否则容易退化成大泥球
- `APP_MODE=all` 与独立部署的行为差异需要测试覆盖（同一套路由，两种装配）

**中性**

- advisory lock 绑定 Postgres，未来换库需重写（但那时并发模型本来就要重审）
