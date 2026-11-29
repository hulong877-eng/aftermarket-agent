# HTTP / Agent 链路基准

## 结论

单机 Docker Compose、mock LLM、20 次请求、并发 5：

```text
requests=20 concurrency=5 ok=20 errors=0
status codes: {201: 20}
qps=5.44 elapsed=3.68s
p50=757.8ms p95=1195.0ms p99=1603.5ms
mean=812.9ms
agent_p95_prom=1844.3ms
llm_calls=4 turns=45 ratio=0.09
```

口径：

- `qps` 是客户端端到端，包含 chat → agent → mock LLM；
- `p95` 是 HTTP 响应时间，不是模型首 token；
- `agent_p95_prom` 是 Prometheus 5 分钟窗口，包含本次之前的请求；
- `llm_calls/turns` 也是 5 分钟窗口，mock 模式下很多轮不走模型，所以只有 0.09；
- 请求数只有 20，是因为 chat 有租户级限流（约 30/min），不是压不上去；要更高 QPS 需要多租户或多实例。

## 复跑

```bash
python bench/bench_chat.py --n 20 --concurrency 5
```

依赖本机栈和 Prometheus（`127.0.0.1:9090`）。`--n` 超过限流阈值会出现 429，脚本会打印状态码分布。
