"""Tiny secret scanner for CI: fails if a tracked file looks like it holds a real key.

It is a safety net, not a replacement for gitleaks. It checks `git ls-files` only,
never reads .env (which is untracked), and prints file:line, never the matched value.
Usage: python scripts/secret_scan.py
"""
import re
import subprocess
import sys

PATTERNS = {
    "groq key": re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    "google key": re.compile(r"AIza[0-9A-Za-z_\-]{35}"),
    "openai/anthropic style key": re.compile(r"sk-(?:ant-)?[A-Za-z0-9_\-]{30,}"),
    "private key block": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "aws access key": re.compile(r"AKIA[0-9A-Z]{16}"),
    "github token": re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"),
}
SKIP_SUFFIX = (".png", ".jpg", ".ico", ".lock", "package-lock.json")
# Deliberately FAKE keys used as guardrail test inputs (they must look like real ones to be detected).
FIXTURES = ("evals/guardrail_prompts.jsonl",)


def scan_text(text: str) -> list[tuple[int, str]]:
    """Return (line number, pattern name) for each suspicious line."""
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        for name, pat in PATTERNS.items():
            if pat.search(line):
                hits.append((n, name))
    return hits


def main() -> int:
    files = subprocess.run(["git", "ls-files"], capture_output=True, text=True,
                           check=True).stdout.split()
    found = 0
    for path in files:
        if path.endswith(SKIP_SUFFIX) or path == "scripts/secret_scan.py" or path in FIXTURES:
            continue
        try:
            text = open(path, encoding="utf-8").read()
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        for n, name in scan_text(text):
            print(f"{path}:{n}: looks like a {name}")
            found += 1
    print(f"secret scan: {found} finding(s) in {len(files)} tracked files")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
