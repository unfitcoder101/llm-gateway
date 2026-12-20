"""The real-run helper only PLANS. Its numbers are estimates and it never touches the network."""
import subprocess
import sys
from pathlib import Path

from evals.real_plan import plan, render


def test_plan_counts_requests_and_prices_from_the_catalog():
    p = plan(10, rpm=10)
    assert p["requests"] == 10 and p["requests_worst_case"] == 20 and p["minutes_at_rpm"] == 1
    assert set(p["per_provider"]) == {"groq", "gemini"}
    for v in p["per_provider"].values():
        assert 0 <= v["expected_usd"] <= v["worst_usd"]
    assert plan(10, 10, repeats=3)["requests"] == 30


def test_render_says_estimate_and_placeholder():
    text = render(plan(5, 10))
    assert "placeholder prices" in text and "Planned real requests : 5" in text


def test_script_never_reads_dotenv_and_asks_for_confirmation():
    src = Path("scripts/run_real_baseline.sh").read_text()
    code = "\n".join(line for line in src.splitlines() if not line.strip().startswith("#"))
    assert ".env" not in code and "source " not in code and "export $(" not in code
    assert 'read -r -p "Type the number' in code and "aborted, nothing sent" in code
    assert "--max-rpm" in code and "--concurrency 1" in code and "docs/results/real/" in code
    assert "git push" not in code and "git commit" not in code


def test_script_aborts_without_the_right_confirmation():
    r = subprocess.run(["bash", "scripts/run_real_baseline.sh"], input="no\n", capture_output=True, text=True,
                       env={"LIMIT": "3", "RPM": "5", "PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": "/tmp",
                            "PY": sys.executable}, timeout=60)
    assert r.returncode == 1 and "aborted, nothing sent" in r.stdout
    assert not any(Path("docs/results").glob("real*"))             # nothing created
