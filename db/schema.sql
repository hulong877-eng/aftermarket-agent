-- 电商售后 Agent 平台 · PostgreSQL 结构
-- 约定：所有业务表带 tenant_id；金额用 numeric(12,2)；时间统一 timestamptz

CREATE TABLE tenants (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name          text NOT NULL,
    plan          text NOT NULL DEFAULT 'basic',
    monthly_quota int  NOT NULL DEFAULT 10000,   -- 次数配额
    created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants(id),
    email      text NOT NULL,
    role       text NOT NULL CHECK (role IN ('customer','agent','supervisor','admin')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, email)
);

-- 密码凭据单独存表：users 只放身份，凭据可独立轮换
CREATE TABLE user_credentials (
    user_id       uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    password_hash text NOT NULL,
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE conversations (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants(id),
    user_id    uuid NOT NULL REFERENCES users(id),
    title      text,
    status     text NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed')),
    mode       text NOT NULL DEFAULT 'bot' CHECK (mode IN ('bot','human')),
    assigned_to uuid REFERENCES users(id),
    handoff_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_conv_tenant ON conversations(tenant_id, created_at DESC);

CREATE TABLE messages (
    id              bigserial PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            text NOT NULL CHECK (role IN ('system','user','assistant','tool')),
    content         text NOT NULL,
    sender_type     text NOT NULL DEFAULT 'user'
                    CHECK (sender_type IN ('user','bot','agent','system','tool')),
    message_id      uuid NOT NULL DEFAULT gen_random_uuid(),
    attachment_keys jsonb,
    tool_calls      jsonb,
    tokens_in       int,
    tokens_out      int,
    trace_id        text,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_msg_conv ON messages(conversation_id, id);
CREATE UNIQUE INDEX uq_msg_message_id ON messages(message_id);

-- 工单：状态机 + 幂等键
CREATE TABLE tickets (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       uuid NOT NULL REFERENCES tenants(id),
    conversation_id uuid REFERENCES conversations(id),
    order_no        text,
    type            text NOT NULL CHECK (type IN ('refund','return','exchange','complaint')),
    status          text NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING','WAIT_APPROVAL','APPROVED','EXECUTING',
                                      'REFUNDED','REFUND_FAILED','REJECTED','CLOSED')),
    amount          numeric(12,2) NOT NULL DEFAULT 0,
    reason          text,
    idem_key        text NOT NULL,
    assignee        uuid REFERENCES users(id),
    sla_due_at      timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, idem_key)                  -- 幂等：同一租户同一业务键只能一张单
);
CREATE INDEX idx_ticket_status ON tickets(tenant_id, status, sla_due_at);

CREATE TABLE ticket_events (
    id         bigserial PRIMARY KEY,
    ticket_id  uuid NOT NULL REFERENCES tickets(id),
    from_state text,
    to_state   text NOT NULL,
    actor      text NOT NULL,                     -- user id / agent / worker
    note       text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_tevent_ticket ON ticket_events(ticket_id, id);

CREATE TABLE approvals (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants(id),
    ticket_id    uuid NOT NULL REFERENCES tickets(id),
    required_role text NOT NULL DEFAULT 'supervisor',
    status       text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPROVED','REJECTED')),
    approver     uuid REFERENCES users(id),
    note         text,
    decided_at   timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_appr_pending ON approvals(tenant_id, status);

-- 订单与物流（mock 外部系统）
CREATE TABLE orders (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants(id),
    order_no   text NOT NULL,
    user_id    uuid REFERENCES users(id),
    status     text NOT NULL CHECK (status IN ('PAID','SHIPPED','DELIVERED','CLOSED')),
    amount     numeric(12,2) NOT NULL,
    refunded_total numeric(12,2) NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, order_no)
);

CREATE TABLE shipments (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    order_no    text NOT NULL,
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    carrier     text NOT NULL,
    tracking_no text NOT NULL,
    status      text NOT NULL CHECK (status IN ('IN_TRANSIT','DELIVERED','RETURNED')),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_ship_order ON shipments(tenant_id, order_no);

-- 退款执行记录：幂等的最后一道防线
CREATE TABLE refunds (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id    uuid NOT NULL REFERENCES tenants(id),
    ticket_id    uuid NOT NULL REFERENCES tickets(id),
    amount       numeric(12,2) NOT NULL,
    status       text NOT NULL CHECK (status IN ('PENDING','SUCCESS','FAILED')),
    idem_key     text NOT NULL,
    provider_ref text,
    error        text,
    attempts     int NOT NULL DEFAULT 0,
    callback_version int NOT NULL DEFAULT 0,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, idem_key)
);

-- 知识库
CREATE TABLE documents (
    id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id  uuid NOT NULL REFERENCES tenants(id),
    title      text NOT NULL,
    source     text NOT NULL,                     -- 文件名/URL
    status     text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','READY','FAILED')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE chunks (
    id          bigserial PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents(id),
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    seq         int NOT NULL,
    content     text NOT NULL,
    meta        jsonb,
    vector_id   text                              -- Chroma 里的 id
);
CREATE INDEX idx_chunk_doc ON chunks(document_id, seq);

-- 审计：v1.1 拆为 auth_audit（gateway）与 business_audit（ticket），见文件末尾
-- 旧的 audit_logs 已废弃，不再创建

-- 可靠事件（outbox）：先落库再投递，worker 补投
CREATE TABLE outbox (
    id           bigserial PRIMARY KEY,
    tenant_id    uuid NOT NULL,
    aggregate_id uuid NOT NULL,
    event_type   text NOT NULL,
    payload      jsonb NOT NULL,
    published_at timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_outbox_unpublished ON outbox(created_at) WHERE published_at IS NULL;

-- 消费去重（worker）
CREATE TABLE consumed_events (
    event_id    text PRIMARY KEY,
    consumer    text NOT NULL,
    consumed_at timestamptz NOT NULL DEFAULT now()
);

-- 幂等请求记录（HTTP 层）
CREATE TABLE idempotency_keys (
    tenant_id  uuid NOT NULL,
    key        text NOT NULL,
    endpoint   text NOT NULL,
    request_hash text NOT NULL DEFAULT '',
    response   jsonb,
    status_code int NOT NULL DEFAULT 200,
    resource_id text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, key, endpoint)
);


-- ===== v1.1 新增（见 docs/RESOLUTIONS.md）=====

CREATE TABLE tenant_settings (
    tenant_id uuid PRIMARY KEY REFERENCES tenants(id),
    approval_threshold numeric(12,2) NOT NULL DEFAULT 200.00,
    monthly_quota int NOT NULL DEFAULT 10000,
    daily_token_limit int NOT NULL DEFAULT 200000,
    model_chat text NOT NULL DEFAULT 'deepseek-chat',
    model_classify text NOT NULL DEFAULT 'deepseek-chat',
    kb_enabled boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE conversation_states (
    conversation_id uuid PRIMARY KEY REFERENCES conversations(id),
    tenant_id uuid NOT NULL,
    state text NOT NULL CHECK (state IN
        ('IDLE','COLLECTING','CONFIRMING','EXECUTING','WAIT_APPROVAL','DONE','HANDOFF','HUMAN')),
    intent text,
    slots jsonb NOT NULL DEFAULT '{}',
    pending jsonb NOT NULL DEFAULT '{}',
    clarify_count int NOT NULL DEFAULT 0,
    prompt_version text NOT NULL DEFAULT 'v1',
    version int NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE ingest_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL,
    document_id uuid NOT NULL,
    status text NOT NULL DEFAULT 'QUEUED'
        CHECK (status IN ('QUEUED','RUNNING','READY','FAILED')),
    error text,
    attempts int NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE notifications (
    id bigserial PRIMARY KEY,
    tenant_id uuid NOT NULL,
    ticket_id uuid,
    event_type text NOT NULL,
    channel text NOT NULL DEFAULT 'mock',
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','SENT','FAILED')),
    attempts int NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    sent_at timestamptz
);

CREATE TABLE auth_audit (
    id bigserial PRIMARY KEY,
    tenant_id uuid,
    user_id uuid,
    action text NOT NULL,
    ip text,
    user_agent text,
    trace_id text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE business_audit (
    id bigserial PRIMARY KEY,
    tenant_id uuid NOT NULL,
    actor text NOT NULL,
    action text NOT NULL,
    target text,
    payload jsonb,
    trace_id text,
    prev_hash text,
    hash text,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 对账差异（v1.2）
CREATE TABLE reconciliation_issues (
    id bigserial PRIMARY KEY,
    tenant_id uuid NOT NULL,
    type text NOT NULL CHECK (type IN ('missing_ticket_writeback','missing_refund','amount_mismatch')),
    ref text NOT NULL,
    detail jsonb,
    status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','AUTO_FIXED','MANUAL','IGNORED')),
    created_at timestamptz NOT NULL DEFAULT now()
);


CREATE TABLE IF NOT EXISTS payment_callbacks (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id   uuid NOT NULL REFERENCES tenants(id),
    event_id    text NOT NULL,
    refund_id   uuid NOT NULL REFERENCES refunds(id),
    version     int  NOT NULL,
    status      text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, event_id)
);
CREATE INDEX IF NOT EXISTS idx_payment_callbacks_refund ON payment_callbacks(refund_id);
CREATE INDEX IF NOT EXISTS idx_tickets_tenant_status_created
    ON tickets (tenant_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS chat_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id uuid NOT NULL REFERENCES tenants(id),
    conversation_id uuid NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    user_message_id bigint,
    idempotency_key text NOT NULL,
    status text NOT NULL DEFAULT 'PENDING',
    attempt int NOT NULL DEFAULT 0,
    error text,
    result_message_id bigint,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    UNIQUE (tenant_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_chat_jobs_status_created ON chat_jobs(status, created_at);
