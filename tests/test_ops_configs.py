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


def test_nginx_conf_is_structurally_sound():
    text = Path("ops/nginx.conf").read_text()
    assert text.count("{") == text.count("}")
    for line in text.splitlines():
        code = line.split("#")[0].strip()
        if code and not code.endswith(("{", "}", ";")):
            raise AssertionError(f"directive without ';': {line!r}")
    assert "proxy_buffering off" in text            # SSE must not be buffered
    assert "gateway-a:8000" in text and "gateway-b:8000" in text


def test_optional_services_are_behind_profiles_and_grafana_files_parse():
    import json
    c = yaml.safe_load(Path("docker-compose.yml").read_text())
    for name in ("gateway-a", "gateway-b", "nginx", "grafana"):
        assert c["services"][name]["profiles"], name
        assert c["services"][name]["deploy"]["resources"]["limits"]["memory"], name   # small footprint
    assert "profiles" not in c["services"]["gateway"]                                # the default stack is unchanged
    assert "admin" not in str(c["services"]["grafana"]["environment"]).replace("grafana_admin", "")  # no inline password
    d = json.loads(Path("ops/grafana/dashboards/gateway.json").read_text())
    assert len(d["panels"]) >= 5
    for f in Path("ops/grafana/provisioning").rglob("*.yml"):
        assert yaml.safe_load(f.read_text())["apiVersion"] == 1


def test_slo_error_ratios_survive_a_gateway_with_no_5xx_series():
    """Found in Grafana: with no 5xx series the ratio was empty ("No data") exactly when all was fine."""
    import re
    from pathlib import Path
    text = Path("ops/slo-rules.yml").read_text()
    numerators = re.findall(r'sum\(rate\(gateway_requests_total\{status=~"5\.\."\}\[\w+\]\)\)', text)
    assert len(numerators) == 4
    for n in numerators:
        assert f"({n} or vector(0))" in text
