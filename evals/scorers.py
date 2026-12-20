"""Deterministic scorers. No model is involved, so these are repeatable.

LLM-judge scores are a separate thing (evals/judge.py) and are never mixed into these.
Every scorer returns {"passed": bool, "score": 0..1, "detail": str}.
Scorer specs come from the dataset item, e.g. {"type": "contains", "any_of": ["paris"]}.
"""
import json
import re
import string

_PUNCT = str.maketrans("", "", string.punctuation)


def normalize(text: str) -> str:
    return " ".join(text.lower().translate(_PUNCT).split())


def _result(passed: bool, detail: str = "", score: float | None = None) -> dict:
    return {"passed": passed, "score": float(passed) if score is None else score, "detail": detail}


# ---------- json + schema ----------

def parse_json(text: str):
    """Parse a JSON object from model output; tolerate ```json fences and surrounding prose."""
    t = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if fence:
        t = fence.group(1).strip()
    try:
        return json.loads(t)
    except ValueError:
        start, end = t.find("{"), t.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(t[start:end + 1])
            except ValueError:
                return None
    return None


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}


def schema_errors(value, schema: dict, path: str = "$") -> list[str]:
    """A deliberately small JSON-Schema subset: type, required, properties, enum, items,
    minimum, maximum. Enough for our datasets without another dependency."""
    errs: list[str] = []
    t = schema.get("type")
    if t == "number":
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif t == "integer":
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif t:
        ok = isinstance(value, _TYPES[t]) and not (t != "boolean" and isinstance(value, bool))
    else:
        ok = True
    if not ok:
        return [f"{path}: expected {t}"]
    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: not in enum")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: above maximum")
    if isinstance(value, dict):
        for k in schema.get("required", []):
            if k not in value:
                errs.append(f"{path}.{k}: missing")
        for k, sub in schema.get("properties", {}).items():
            if k in value:
                errs += schema_errors(value[k], sub, f"{path}.{k}")
    if isinstance(value, list) and "items" in schema:
        for i, v in enumerate(value):
            errs += schema_errors(v, schema["items"], f"{path}[{i}]")
    return errs


# ---------- scorers ----------

def score_exact(spec, expected, text):
    got, want = (normalize(text), normalize(str(expected))) if spec.get("normalize") else (text.strip(), str(expected))
    return _result(got == want, f"got {got[:40]!r}")


def score_contains(spec, expected, text):
    options = spec.get("any_of") or [str(expected)]
    low = normalize(text)
    hit = next((o for o in options if normalize(o) in low), None)
    return _result(hit is not None, f"looked for any of {options}")


def score_regex(spec, expected, text):
    return _result(re.search(spec["pattern"], text, re.S) is not None, spec["pattern"])


def score_json_schema(spec, expected, text):
    value = parse_json(text)
    if value is None:
        return _result(False, "not valid JSON")
    errs = schema_errors(value, spec["schema"])
    return _result(not errs, "; ".join(errs[:3]))


def _field_equal(a, b) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) < 1e-6
    return isinstance(a, str) and isinstance(b, str) and normalize(a) == normalize(b) or a == b


def score_extraction(spec, expected, text):
    """Schema-valid AND every field correct to pass. score = fraction of fields correct."""
    value = parse_json(text)
    if not isinstance(value, dict):
        return _result(False, "not a JSON object", 0.0)
    errs = schema_errors(value, spec["schema"])
    right = {k: (k in value and _field_equal(value[k], v)) for k, v in expected.items()}
    frac = sum(right.values()) / len(right)
    wrong = [k for k, ok in right.items() if not ok]
    return _result(not errs and not wrong, f"schema errors={len(errs)} wrong fields={wrong}", frac)


def _check(check: dict, text: str) -> bool:
    (name, arg), = check.items()
    words = text.split()
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    return {
        "lowercase": lambda: text == text.lower(),
        "word_count": lambda: len(re.findall(r"[A-Za-z0-9'’-]+", text)) == arg,
        "max_words": lambda: len(words) <= arg,
        "ends_with": lambda: text.strip().endswith(arg),
        "starts_with": lambda: text.strip().startswith(arg),
        "contains_all": lambda: all(a.lower() in text.lower() for a in arg),
        "forbid_chars": lambda: not any(c in text for c in arg),
        "line_count": lambda: len(lines) == arg,
        "line_prefix": lambda: bool(lines) and all(ln.startswith(arg) for ln in lines),
    }[name]()


def score_constraints(spec, expected, text):
    results = {json.dumps(c): _check(c, text) for c in spec["checks"]}
    failed = [k for k, ok in results.items() if not ok]
    return _result(not failed, f"failed checks: {failed}", sum(results.values()) / len(results))


SCORERS = {"exact": score_exact, "contains": score_contains, "regex": score_regex,
           "json_schema": score_json_schema, "extraction": score_extraction,
           "constraints": score_constraints}


def score(item: dict, text: str) -> dict:
    spec = item["scorer"]
    return SCORERS[spec["type"]](spec, item.get("expected"), text or "")
