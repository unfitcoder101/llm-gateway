"""Every test and result file named in docs/CLAIMS.md must exist (so the ledger cannot silently rot)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT = (ROOT / "docs" / "CLAIMS.md").read_text()


def test_every_referenced_test_exists():
    refs = set(re.findall(r"`(tests/test_[a-z0-9_]+\.py)::([A-Za-z0-9_]+)", TEXT))
    assert len(refs) > 40
    missing = []
    for path, name in refs:
        src = (ROOT / path).read_text() if (ROOT / path).exists() else ""
        if not re.search(rf"def {name}\b", src):
            missing.append(f"{path}::{name}")
    assert not missing, missing


def test_every_referenced_file_exists():
    files = set(re.findall(r"`((?:docs|tests|scripts|evals)/[A-Za-z0-9_./-]+?\.(?:md|json|py|jsonl))", TEXT))
    missing = [f for f in files if not (ROOT / f).exists()]
    assert not missing, missing
