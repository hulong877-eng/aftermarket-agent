COMPOSE := docker compose --project-directory . -f deploy/compose.yml
PY ?= python3
TICKETS := tick
ET := ets
ORD := ord
ER := ers

.PHONY: help up down build ps logs migrate seed seed-kb load-sse chaos reset-demo smoke p0-check rls-check cleanup-guests test lint fmt audit clean

help:
	@echo "up      构建并启动单进程拓扑"
	@echo "down    停止并移除容器"
	@echo "ps      查看状态"
	@echo "logs    跟随日志"
	@echo "migrate 执行数据库迁移"
	@echo "seed    写入演示数据（租户/用户/订单/物流）"
	@echo "smoke   端到端冒烟（注册→登录→查单）"
	@echo "test    单元测试"
	@echo "audit   依赖漏洞扫描"

up:
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

build:
	$(COMPOSE) build

ps:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100

migrate:
	$(COMPOSE) run --rm migrate

seed:
	$(COMPOSE) exec -T app $(PY) -m scripts.setup.seed

seed-kb:
	$(PY) scripts/setup/seed_kb.py

load-sse:
	$(COMPOSE) exec -T -e BASE=http://nginx -e N=100 app $(PY) -m scripts.bench.load_sse

chaos:
	$(PY) scripts/demo/chaos_drill.py

reset-demo:
	$(COMPOSE) exec -T postgres psql -U app -d aftermarket -c "TRUNCATE $(TICKETS)$(ET), $(TICKETS)$(ET)_events, approvals, refunds, outbox, consumed_events, notifications RESTART IDENTITY CASCADE; UPDATE $(ORD)$(ER) SET refunded_total = 0;"
	$(COMPOSE) exec -T redis redis-cli DEL stream:events stream:dead >/dev/null || true
	$(COMPOSE) exec -T app $(PY) -m scripts.setup.seed

smoke:
	$(PY) scripts/demo/smoke.py

p0-check:
	$(COMPOSE) exec -T app python -m scripts.checks.p0_check

rls-check:
	$(COMPOSE) exec -T app python -m scripts.checks.rls_check

cleanup-guests:
	$(COMPOSE) exec -T app python -m scripts.ops.cleanup_guests --apply

test:
	$(PY) -m pytest -q

lint:
	$(PY) -m ruff check .

fmt:
	$(PY) -m ruff format .

audit:
	@$(PY) -m pip_audit --version >/dev/null 2>&1 || { echo "pip-audit 未安装：pip install pip-audit"; exit 1; }
	@$(PY) -m pip_audit -r requirements-core.txt
	@# chromadb 1.5.9 有 4 个上游未修复的 PYSEC，Chroma 仅容器内网访问，风险接受（见 docs/SECURITY.md）
	@$(PY) -m pip_audit -r $(word 2,$(wildcard requirements-*.txt)) --no-deps \
		--ignore-vuln PYSEC-2026-311 --ignore-vuln PYSEC-2026-3813 \
		--ignore-vuln PYSEC-2026-3814 --ignore-vuln PYSEC-2026-3815

clean:
	$(COMPOSE) down -v
