# 支付回调设计（mock）

## 结论先说

这不是支付渠道对接，是**回调入口的工程约束验证**。当前 `order` 服务提供：

```
POST /internal/payments/mock-callback
```

只在容器网络内可达（Nginx 不转发 `/internal/*`），并且要求内部令牌。

## 校验顺序

1. `X-Internal-Token`：服务间令牌，常量时间比较
2. `X-Signature`：HMAC-SHA256(`timestamp + "." + raw_body`)，密钥 `PAYMENT_MOCK_SECRET`
3. `X-Timestamp`：与服务器时间差超过 300 秒拒绝（防重放）
4. `event_id` 唯一键 `(tenant_id, event_id)`：重复回调直接返回 `deduped`
5. `version`：只接受严格大于 `refunds.callback_version` 的回调，旧版本返回 `stale`

## 请求示例

```bash
BODY='{"event_id":"evt-1","refund_id":"<uuid>","status":"SUCCESS","version":2}'
TS=$(date +%s)
SIG=$(python3 - <<PY
import hmac, hashlib
secret = "your-payment-mock-secret"
ts = "$TS"
body = '''$BODY'''.encode()
print(hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest())
PY
)

curl -X POST http://127.0.0.1:18001/internal/payments/mock-callback \
  -H "Content-Type: application/json" \
  -H "X-Internal-Token: $INTERNAL_TOKEN" \
  -H "X-Tenant-Id: $TENANT_ID" \
  -H "X-Timestamp: $TS" \
  -H "X-Signature: $SIG" \
  --data "$BODY"
```

## 返回

| 情况 | 返回 |
|---|---|
| 验签/时间窗失败 | 401 |
| 重复 `event_id` | `{"deduped": true}` |
| 旧版本 | `{"stale": true, "current_version": n}` |
| 生效 | `{"applied": true, "status": "SUCCESS", "version": 2}` |

## 测试

- 单测：`tests/unit/test_webhook.py`（验签、过期、版本顺序）
- E2E：`tests/integration/test_callback.py`（错误签名、过期、重复、乱序、生效）

## 边界

当前只是 mock：

- 没有真实渠道的证书/公钥验签
- 没有异步通知重试与补偿任务
- 没有日终对账文件
- 没有渠道侧的幂等键语义
- **不驱动工单状态**：callback 只更新 `refunds.status/callback_version`，不写 outbox，也不改 ticket；同步退款成功后若回调 `FAILED`，`tickets.status` 仍是 `REFUNDED`，状态会分叉
- 真实渠道需要由 callback 发 outbox 事件，再由 worker 统一同步 ticket/通知，并做对账补偿

真实接入时，以上每一项都要补；这里的价值是证明我知道回调最容易出事的四个点：**验签、重放、重复、乱序**。
