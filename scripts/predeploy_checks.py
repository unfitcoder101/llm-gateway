"""Static pre-deploy checks (no network, no secrets, nothing is started).

    python scripts/predeploy_checks.py [repo_root]      # exit 1 if any check fails

Checks:
  1. every env var in render.yaml is read by config.py (or the Dockerfile, for PORT) AND documented in docs/DEPLOY.md
  2. render.yaml holds no real values: secret-named vars must be `sync: false`, no value looks like a secret
  3. frontend/vercel.json parses
  4. VITE_ variables carry no secrets (names, .env* files, source, vercel.json)
scripts/predeploy_check.sh runs this and then the full test suite, ruff and mypy.
"""
import json
import re
import sys
from pathlib import Path

import yaml

SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|PRIVATE)", re.I)
# Things that are secret-NAMED but safe to be unset-by-value: none. Redis URL carries a password.
ALWAYS_SYNC_FALSE = {"REDIS_URL"}
SECRET_VALUE = re.compile(
    r"gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-[A-Za-z0-9_-]{20,}|ghp_[A-Za-z0-9]{30,}"
    r"|rediss?://[^\s\"<>]*:[^\s\"<>@]+@|-----BEGIN [A-Z ]*PRIVATE KEY|[A-Fa-f0-9]{40,}")


def render_env(root: Path) -> list[dict]:
    doc = yaml.safe_load((root / "render.yaml").read_text())
    return [v for svc in doc.get("services", []) for v in svc.get("envVars", [])]


def check_env_documented(root: Path) -> list[str]:
    config = (root / "config.py").read_text() + (root / "Dockerfile").read_text()
    deploy = (root / "docs" / "DEPLOY.md").read_text()
    out = []
    for v in render_env(root):
        name = v["key"]
        if not re.search(rf"\b{re.escape(name)}\b", config):
            out.append(f"{name}: render.yaml sets it but config.py / Dockerfile never read it")
        if not re.search(rf"\b{re.escape(name)}\b", deploy):
            out.append(f"{name}: render.yaml sets it but docs/DEPLOY.md does not mention it")
    return out


def check_no_real_values(root: Path) -> list[str]:
    out = []
    for v in render_env(root):
        name, has_value = v["key"], "value" in v
        secret_named = bool(SECRET_NAME.search(name)) or name in ALWAYS_SYNC_FALSE
        if secret_named and has_value:
            out.append(f"{name}: secret-named variable has a value in render.yaml (must be `sync: false`)")
        if has_value and SECRET_VALUE.search(str(v["value"])):
            out.append(f"{name}: value looks like a secret")
        if not has_value and v.get("sync") is not False and "generateValue" not in v:
            out.append(f"{name}: no value and not `sync: false` (Render would not ask for it)")
    return out


def check_vercel_json(root: Path) -> list[str]:
    p = root / "frontend" / "vercel.json"
    try:
        json.loads(p.read_text())
    except (OSError, ValueError) as e:
        return [f"frontend/vercel.json: {e}"]
    return []


def check_vite_vars(root: Path) -> list[str]:
    fe = root / "frontend"
    out = []
    names: dict[str, str] = {}
    for f in list(fe.glob(".env*")) + list(fe.glob("vercel.json")):
        for ln in f.read_text().splitlines():
            m = re.match(r"\s*(VITE_[A-Z0-9_]+)\s*=\s*(.*)", ln)
            if m:
                names[m.group(1)] = f"{f.name}: {m.group(2).strip()}"
        if f.name == "vercel.json":
            names.update({n: f.name for n in re.findall(r"VITE_[A-Z0-9_]+", f.read_text())})
    for f in list((fe / "src").rglob("*.js*")):
        for n in re.findall(r"import\.meta\.env\.(VITE_[A-Z0-9_]+)", f.read_text()):
            names.setdefault(n, str(f.relative_to(root)))
    for n, where in sorted(names.items()):
        if SECRET_NAME.search(n):
            out.append(f"{n} ({where}): name looks like a secret; every VITE_ variable is public JavaScript")
        if SECRET_VALUE.search(where):
            out.append(f"{n} ({where}): value looks like a secret")
    return out


CHECKS = [("render.yaml env vars are read by config.py and documented", check_env_documented),
          ("render.yaml has no real values", check_no_real_values),
          ("frontend/vercel.json parses", check_vercel_json),
          ("VITE_ variables contain no secrets", check_vite_vars)]


def main(root: Path) -> int:
    bad = 0
    for title, fn in CHECKS:
        problems = fn(root)
        print(f"{'FAIL' if problems else 'ok  '} {title}")
        for p in problems:
            print(f"       - {p}")
        bad += bool(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent))
