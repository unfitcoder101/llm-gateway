"""Regression gate: compare a candidate eval report to a saved baseline.

    python -m evals.gate --baseline docs/results/base.json --candidate new.json

Fails (exit 1) only when ALL three hold, per scope (overall and each category):
  1. the drop in pass rate is larger than --max-drop (a practical-size threshold),
  2. the paired-bootstrap 95% interval of the difference excludes zero (not just noise),
  3. at least --min-n items were compared (a tiny sample can't fail the build).
Items are paired by id, so each case is compared with itself. The McNemar exact p-value is
printed too. Why three conditions: any one alone either flaps on noise (1), flags
meaningless 0.1% drops (2), or fires on 5 samples (3).
"""
import argparse
import json
import sys

from evals.stats import mcnemar_exact, paired_bootstrap


def compare(base: dict, cand: dict, max_drop=0.05, min_n=30) -> dict:
    b = {r["id"]: r for r in base["results"]}
    c = {r["id"]: r for r in cand["results"]}
    ids = sorted(set(b) & set(c))
    scopes = {"overall": ids}
    for cat in sorted({b[i]["category"] for i in ids}):
        scopes[cat] = [i for i in ids if b[i]["category"] == cat]
    out, failed = {}, False
    for name, sids in scopes.items():
        a = [float(b[i]["passed"]) for i in sids]
        z = [float(c[i]["passed"]) for i in sids]
        diff, lo, hi = paired_bootstrap(a, z)
        p = mcnemar_exact([bool(x) for x in a], [bool(x) for x in z])
        regress = len(sids) >= min_n and diff < -max_drop and hi < 0
        failed |= regress
        out[name] = {"n": len(sids), "diff": round(diff, 4), "ci95": [round(lo, 4), round(hi, 4)],
                     "mcnemar_p": round(p, 5), "regression": regress}
    return {"failed": failed, "max_drop": max_drop, "min_n": min_n, "scopes": out,
            "missing_in_candidate": sorted(set(b) - set(c))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--candidate", required=True)
    ap.add_argument("--max-drop", type=float, default=0.05)
    ap.add_argument("--min-n", type=int, default=30)
    a = ap.parse_args(argv)
    base, cand = (json.load(open(p)) for p in (a.baseline, a.candidate))
    res = compare(base, cand, a.max_drop, a.min_n)
    for name, s in res["scopes"].items():
        flag = "REGRESSION" if s["regression"] else "ok"
        print(f"{name:24s} n={s['n']:3d} diff={s['diff']:+.3f} ci95={s['ci95']} p={s['mcnemar_p']} {flag}")
    print("GATE: FAIL" if res["failed"] else "GATE: pass")
    return 1 if res["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
