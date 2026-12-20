"""scripts/demo.sh runs offline, tells the truth about what it is, and leaves nothing behind."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def code_lines(path: str) -> str:
    return "\n".join(ln for ln in (ROOT / path).read_text().splitlines() if not ln.lstrip().startswith("#"))


def test_demo_runs_end_to_end_and_tells_the_story():
    before = sorted(p.name for p in ROOT.iterdir())
    r = subprocess.run(["bash", "scripts/demo.sh", "--fast"], cwd=ROOT, capture_output=True, text=True, timeout=180,
                       env={**os.environ, "PY": sys.executable})
    out = r.stdout
    assert r.returncode == 0, r.stderr[-1500:]
    assert "SIMULATED DEMO: mock providers" in out and "simulated" in out.splitlines()[-1].lower()
    assert "RESULT protections OFF: FAILED" in out and "RESULT protections ON: PASSED" in out
    assert "mock-agent-a:server_error -> mock-agent-a:server_error -> mock-agent-b:ok" in out
    assert "FIRST OBSERVED FAILURE" in out and "INFERRED (not confirmed" in out and "confirmed=True" not in out
    assert '"status": "needs_human_label"' in out and '"expected": null' in out
    assert "/Users/" not in out and "/var/folders" not in out                       # no local paths on screen
    assert sorted(p.name for p in ROOT.iterdir()) == before                          # nothing left in the repo


def test_demo_script_never_touches_secrets_docker_or_the_network():
    code = code_lines("scripts/demo.sh") + code_lines("scripts/demo_run.py")
    for bad in (".env", "docker", "curl", "http://", "https://", "git push", "GROQ", "GEMINI", "API_KEY", "printenv"):
        assert bad not in code.replace('base_url="http://demo"', ""), bad


def test_demo_doc_has_script_and_checklists():
    doc = (ROOT / "docs" / "DEMO.md").read_text()
    for need in ("90-second", "Screenshot checklist", "Never put on screen", ".env", "SIMULATED", "Do NOT claim"):
        assert need in doc, need
