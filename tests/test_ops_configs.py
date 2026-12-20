"""Syntax/structure checks for ops configs (promtool is not available here, so this is NOT a full validation)."""
from pathlib import Path

import yaml


def load(name):
    return yaml.safe_load(Path("ops", name).read_text())


def test_slo_rules_have_the_expected_shape():
    d = load("slo-rules.yml")
    rules = [r for g in d["groups"] for r in g["rules"]]
    records = {r["record"] for r in rules if "record" in r}
    alerts = {r["alert"]: r for r in rules if "alert" in r}
    assert {"gateway:slo_error_ratio:rate5m", "gateway:slo_error_ratio:rate1h", "gateway:slo_error_ratio:rate6h"} <= records
    for a in alerts.values():   # each alert needs a long AND a short window
        assert " and " in a["expr"].replace("\n", " ") and a["labels"]["severity"]
    fast = alerts["GatewayErrorBudgetFastBurn"]["expr"]
    assert "14.4" in fast and "rate1h" in fast and "rate5m" in fast
    # every recorded series an alert uses is actually recorded
    for a in alerts.values():
        for token in a["expr"].split():
            if token.startswith("gateway:slo_error_ratio"):
                assert token in records


def test_prometheus_loads_both_rule_files_and_compose_mounts_them():
    p = load("prometheus.yml")
    assert "/etc/prometheus/slo-rules.yml" in p["rule_files"]
    c = yaml.safe_load(Path("docker-compose.yml").read_text())
    vols = " ".join(c["services"]["prometheus"]["volumes"])
    assert "slo-rules.yml" in vols and "prometheus-rules.yml" in vols
