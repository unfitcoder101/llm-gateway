"""Commands written in README/docs must point at things that exist, with flags the program really has."""
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")), ROOT / "exercises" / "README.md", ROOT / "STATE.md"]
# Lines in these docs that describe commands for someone ELSE'S machine or optional installs are still checked
# for module/script existence; flags are checked only for modules that answer --help.
CMD = re.compile(r"(?:\.venv(?:-ml)?/bin/)?python3? -m ([A-Za-z_][\w.]*)([^\n`|;&]*)")
SCRIPT = re.compile(r"(?<![\w/.-])(scripts/[A-Za-z0-9_]+\.(?:sh|py))")
SKIP_MODULES = {"pytest", "uvicorn", "pip", "venv", "http.server", "json.tool", "mutmut", "pip_audit", "ruff", "mypy", "coverage"}


def documented():
    for doc in DOCS:
        for line in doc.read_text().splitlines():
            for m in CMD.finditer(line):
                yield doc.name, m.group(1), m.group(2)


def test_every_documented_python_module_exists():
    missing = sorted({(d, mod) for d, mod, _ in documented()
                      if mod.split(".")[0] not in SKIP_MODULES and importlib.util.find_spec(mod) is None})
    assert not missing, missing


def test_every_documented_script_exists():
    missing = sorted({(d.name, s) for d in DOCS for s in SCRIPT.findall(d.read_text()) if not (ROOT / s).exists()})
    assert not missing, missing


def test_documented_flags_exist_for_modules_that_answer_help():
    helps: dict[str, str | None] = {}
    bad = []
    for doc, mod, rest in documented():
        flags = re.findall(r"(?<![\w-])(--[a-z][a-z0-9-]*)", rest)
        if not flags or mod.split(".")[0] in SKIP_MODULES:
            continue
        if mod not in helps:
            r = subprocess.run([sys.executable, "-m", mod, "--help"], cwd=ROOT, capture_output=True, text=True, timeout=60)
            helps[mod] = r.stdout + r.stderr if r.returncode == 0 else None
        text = helps[mod]
        if text is None:
            continue
        # argparse subcommands (forensics find --json) list their flags in sub-help, so accept either
        for f in flags:
            if f not in text and not _sub_has(mod, rest, f):
                bad.append((doc, mod, f))
    assert not bad, bad


def _sub_has(mod: str, rest: str, flag: str) -> bool:
    words = [w for w in rest.split() if re.fullmatch(r"[a-z_]+", w)]
    for w in words[:1]:
        r = subprocess.run([sys.executable, "-m", mod, w, "--help"], cwd=ROOT, capture_output=True, text=True, timeout=60)
        if flag in r.stdout + r.stderr:
            return True
    return False


@pytest.mark.parametrize("path", ["scripts/demo.sh", "scripts/run_real_baseline.sh", "scripts/smoke.sh", "scripts/chaos_demo.sh"])
def test_shell_scripts_are_executable_and_parse(path):
    assert (ROOT / path).stat().st_mode & 0o111, f"{path} is not executable"
    assert subprocess.run(["bash", "-n", str(ROOT / path)]).returncode == 0
