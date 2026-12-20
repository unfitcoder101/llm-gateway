import json
from pathlib import Path

import pytest

from evals.judge import agreement, load_calibration, parse_verdict
from evals.scorers import normalize, parse_json, schema_errors, score

EX_SCHEMA = {"type": "object", "required": ["vendor", "amount"],
             "properties": {"vendor": {"type": "string"}, "amount": {"type": "number"}}}


def item(spec, expected=None):
    return {"scorer": spec, "expected": expected}


def test_exact_normalizes_case_and_punctuation():
    it = item({"type": "exact", "normalize": True}, "positive")
    assert score(it, "Positive.")["passed"] and not score(it, "mostly positive")["passed"]


def test_contains_any_of():
    it = item({"type": "contains", "any_of": ["7", "seven"]})
    assert score(it, "There are Seven continents.")["passed"]
    assert not score(it, "Six.")["passed"]


def test_regex():
    assert score(item({"type": "regex", "pattern": r"^\d{4}-\d{2}-\d{2}$"}), "2024-01-15")["passed"]


def test_parse_json_handles_fences_and_prose():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Here you go: {"a": 1} hope it helps') == {"a": 1}
    assert parse_json("no json here") is None


def test_schema_rejects_wrong_types_and_missing_keys():
    assert schema_errors({"vendor": "x", "amount": 3}, EX_SCHEMA) == []
    assert schema_errors({"vendor": "x", "amount": "3"}, EX_SCHEMA)
    assert schema_errors({"vendor": "x"}, EX_SCHEMA) == ["$.amount: missing"]
    assert schema_errors({"vendor": "x", "amount": True}, EX_SCHEMA)  # bool is not a number


def test_extraction_is_field_level():
    it = item({"type": "extraction", "schema": EX_SCHEMA}, {"vendor": "Acme", "amount": 10})
    ok = score(it, '{"vendor": "acme", "amount": 10.0}')
    half = score(it, '{"vendor": "Acme", "amount": 11}')
    assert ok["passed"] and ok["score"] == 1.0
    assert not half["passed"] and half["score"] == 0.5
    assert score(it, "sorry")["score"] == 0.0


@pytest.mark.parametrize("check,text,ok", [
    ({"lowercase": True}, "all lower", True), ({"lowercase": True}, "Not lower", False),
    ({"word_count": 3}, "one two three", True), ({"word_count": 3}, "one two", False),
    ({"ends_with": "!"}, "wow!", True), ({"forbid_chars": "eE"}, "a cat sat", True),
    ({"forbid_chars": "eE"}, "the cat", False), ({"line_count": 3}, "- a\n- b\n- c", True),
    ({"line_prefix": "- "}, "- a\n* b", False), ({"starts_with": "Sure"}, "Sure, here", True),
    ({"max_words": 3}, "a b c d", False), ({"contains_all": ["blue"]}, "A Blue sky", True),
])
def test_constraints(check, text, ok):
    assert score(item({"type": "constraints", "checks": [check]}), text)["passed"] is ok


def test_golden_sets_are_well_formed_and_all_draft():
    paths = sorted(Path("evals/datasets").glob("*.jsonl"))
    assert len(paths) == 4
    ids = set()
    for p in paths:
        items = [json.loads(line) for line in p.read_text().splitlines()]
        assert 38 <= len(items) <= 45
        for it in items:
            assert it["label_status"] == "draft" and it["id"] not in ids
            ids.add(it["id"])
            assert it["scorer"]["type"] and it["messages"]


def test_each_golden_expected_answer_passes_its_own_scorer():
    """Sanity check on the labels: a perfect answer must score as passing."""
    perfect = {"exact": lambda it: str(it["expected"]),
               "contains": lambda it: " ".join(it["scorer"].get("any_of") or [it["expected"]]),
               "extraction": lambda it: json.dumps(it["expected"])}
    for p in Path("evals/datasets").glob("*.jsonl"):
        for line in p.read_text().splitlines():
            it = json.loads(line)
            if it["scorer"]["type"] in perfect:
                assert score(it, perfect[it["scorer"]["type"]](it))["passed"], it["id"]


def test_normalize():
    assert normalize("  Hello,   WORLD! ") == "hello world"


def test_judge_parse_and_agreement():
    assert parse_verdict("GOOD") is True and parse_verdict("bad.") is False
    assert parse_verdict("maybe") is None
    cal = load_calibration()
    assert len(cal) >= 12 and {c["label"] for c in cal} == {True, False}
    perfect = agreement([c["label"] for c in cal], [c["label"] for c in cal])
    assert perfect["accuracy"] == 1.0 and perfect["kappa"] == 1.0
    always_good = agreement([c["label"] for c in cal], [True] * len(cal))
    assert always_good["kappa"] == 0.0
