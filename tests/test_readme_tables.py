"""The README's bench table is generated from the saved result; it must never drift from it."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_readme_bench_table_matches_the_saved_result():
    r = subprocess.run([sys.executable, "scripts/build_readme_tables.py", "--check"], cwd=ROOT)
    assert r.returncode == 0, "README.md is stale: run `python scripts/build_readme_tables.py`"


def test_platform_summary_matches_the_saved_bench():
    import json
    bench = json.loads((ROOT / "docs/results/bench-mock-r3-contracts.json").read_text())
    summ = json.loads((ROOT / "frontend/public/platform-summary.json").read_text())
    for s, m in bench["summary"].items():
        assert summ["bench"]["scenarios"][s] == {"off": m["protections_off"]["pass_rate"], "on": m["protections_on"]["pass_rate"]}
