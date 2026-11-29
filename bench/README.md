# HTTP / Agent 链路基准

## 结论

单机 Docker Compose、`LLM_MOCK=1`、3 个游客租户、45 次请求、并发 6：

```text
tenants=3
requests=45 concurrency=6 ok=45 errors=0
status codes: {201: 45}
qps=19.80 elapsed=2.27s
p50=270.7ms p95=592.0ms p99=680.3ms
mean=296.8ms
llm_ratio=unavailable（mock 模式没有真实模型调用）
```

口径：

- `qps` 是客户端端到端，包含 gateway → chat → agent → mock 工具链；
- `p95` 是 HTTP 响应时间，不是模型首 token；
- 用 3 个游客租户分散请求，是为了绕开单租户约 30/min 的限流；没有改服务端限流；
- `LLM_MOCK=1` 时 Agent 走关键词/确定性路径，所以没有 `llm_calls_total`，不计算模型调用占比；
- 这是单机、短时压测，不能外推成生产 QPS。

## 过程中暴露并修掉的问题

第一次用 6 租户、并发 12、真实模型跑时，60 个请求全部 504：

```text
chat: QueuePool limit of size 5 overflow 5 reached
```

原因：`send_message` 在整个 agent 调用（最长 90s）期间占着 DB 会话。已改成限流用短会话，agent 调用期间不持有连接；这是代码修复，不是靠调大 pool 掩盖。

## 复跑

```bash
python bench/bench_chat.py --n 45 --concurrency 6 --tenants 3
```

游客创建有 IP 级每小时限制（约 10 个），重复跑出现 429 时换时间窗口或减少 `--tenants`。要测真实模型，把 `LLM_MOCK=0` 并配置 key，数字会显著变慢。
