"""可观测性配置静态检查：Prometheus scrape 与 Grafana 告警规则是否真的包含关键项。"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
ok = True


def check(name: str, cond: bool, extra: str = "") -> None:
    global ok
    print(("PASS  " if cond else "FAIL  ") + name + (f"  {extra}" if extra else ""))
    ok = ok and cond


def main() -> int:
    prom = yaml.safe_load((ROOT / "deploy/prometheus/prometheus.yml").read_text(encoding="utf-8"))
    jobs = {j["job_name"]: j for j in prom.get("scrape_configs", [])}
    check("prometheus 包含 aftermarket job", "aftermarket" in jobs)
    targets = []
    for j in jobs.values():
        for static in j.get("static_configs", []):
            targets.extend(static.get("targets", []))
    check("prometheus 抓取 worker metrics", "worker:9101" in targets, str(targets[-3:]))

    rules = yaml.safe_load(
        (ROOT / "deploy/grafana/provisioning/alerting/rules.yml").read_text(encoding="utf-8")
    )
    uids = [r.get("uid") for g in rules.get("groups", []) for r in g.get("rules", [])]
    for uid in ("5xx-error-count", "stream-pending-backlog", "refund-failure-rate"):
        check(f"告警规则存在 {uid}", uid in uids)

    ds = yaml.safe_load(
        (ROOT / "deploy/grafana/provisioning/datasources/ds.yml").read_text(encoding="utf-8")
    )
    datasource_uids = [d.get("uid") for d in ds.get("datasources", [])]
    check("Grafana datasource uid 为 prometheus", "prometheus" in datasource_uids)

    schema = (ROOT / "db/schema.sql").read_text(encoding="utf-8")
    check("schema 包含 payment_callbacks", "payment_callbacks" in schema)
    check("schema 包含工单索引", "idx_tickets_tenant_status_created" in schema)

    print("\nOBSERVABILITY CHECK", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
