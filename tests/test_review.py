"""Human label review: nothing is approved unless a human types an answer."""
import json

import pytest

from evals import review
from evals.data import load_items, review_share


def write(tmp_path, items, name="factual_qa"):
    p = tmp_path / f"{name}.jsonl"
    p.write_text("".join(json.dumps(i) + "\n" for i in items))
    return p


def item(i, status="draft", **kw):
    base = {"id": f"factual_qa-{i:03d}", "category": "factual_qa",
            "messages": [{"role": "user", "content": f"Question {i}?"}],
            "scorer": {"type": "contains", "any_of": ["paris"]}, "expected": "paris", "label_status": status}
    return {**base, **kw}


def feed(*answers):
    it = iter(answers)

    def fn(prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None
    return fn


def run(tmp_path, answers, **kw):
    out = []
    summary = review.review(tmp_path, input_fn=feed(*answers), output_fn=out.append, reviewer="hv", **kw)
    return summary, "\n".join(map(str, out))


def reload(p):
    return [json.loads(line) for line in p.read_text().splitlines()]


def test_accept_marks_reviewed_with_who_and_when(tmp_path):
    p = write(tmp_path, [item(1), item(2)])
    s, _ = run(tmp_path, ["a", "q"])
    rows = reload(p)
    assert rows[0]["label_status"] == "reviewed" and rows[0]["reviewed_by"] == "hv" and rows[0]["reviewed_at"]
    assert rows[1]["label_status"] == "draft" and "reviewed_by" not in rows[1]
    assert s["accepted"] == 1


def test_skip_and_quit_and_eof_change_nothing(tmp_path):
    p = write(tmp_path, [item(1), item(2), item(3)])
    before = p.read_text()
    run(tmp_path, ["s", "s", "q"])
    assert p.read_text() == before
    run(tmp_path, [])                                      # EOF straight away: no auto-approval
    assert p.read_text() == before


def test_unknown_input_is_not_an_approval(tmp_path):
    p = write(tmp_path, [item(1)])
    run(tmp_path, ["yes", "", "ok", "A ", "q"])           # only a bare "a" accepts; "A " is not exact
    assert reload(p)[0]["label_status"] == "draft"


def test_edit_replaces_expected_and_any_of_then_marks_reviewed(tmp_path):
    p = write(tmp_path, [item(1)])
    run(tmp_path, ["e", '"lyon"', "lyon, lyons", "q"])
    r = reload(p)[0]
    assert r["expected"] == "lyon" and r["scorer"]["any_of"] == ["lyon", "lyons"] and r["label_status"] == "reviewed"


def test_edit_accepts_json_for_structured_expected(tmp_path):
    p = write(tmp_path, [item(1, expected={"vendor": "A", "amount": 1}, scorer={"type": "extraction", "schema": {}})],
              "extraction")
    run(tmp_path, ["e", '{"vendor": "B", "amount": 2.5}', "q"])
    assert reload(p)[0]["expected"] == {"vendor": "B", "amount": 2.5}


def test_edit_with_invalid_json_for_a_dict_keeps_the_item_draft(tmp_path):
    p = write(tmp_path, [item(1, expected={"a": 1}, scorer={"type": "extraction", "schema": {}})])
    run(tmp_path, ["e", "{not json", "q"])
    assert reload(p)[0]["label_status"] == "draft"


def test_reject_needs_a_reason_and_excludes_the_item_from_loading(tmp_path):
    p = write(tmp_path, [item(1), item(2)])
    run(tmp_path, ["r", "", "q"])                          # empty reason: nothing happens
    assert reload(p)[0]["label_status"] == "draft"
    run(tmp_path, ["r", "ambiguous question", "q"])
    r = reload(p)[0]
    assert r["label_status"] == "rejected" and r["rejected_reason"] == "ambiguous question"
    ids = [i["id"] for i in load_items(("factual_qa",), tmp_path)]
    assert ids == ["factual_qa-002"]                       # rejected items are not evaluated


def test_already_reviewed_items_are_not_shown_again(tmp_path):
    write(tmp_path, [item(1, "reviewed"), item(2)])
    _, out = run(tmp_path, ["q"])
    assert "factual_qa-002" in out and "factual_qa-001" not in out


def test_category_filter_and_reviewer_is_required(tmp_path):
    write(tmp_path, [item(1)])
    with pytest.raises(ValueError):
        review.review(tmp_path, input_fn=feed("q"), output_fn=lambda *_: None, reviewer="  ")
    s, out = run(tmp_path, ["q"], category="classification")
    assert s["shown"] == 0


def test_review_share_counts_reviewed_over_non_rejected(tmp_path):
    items = [item(1, "reviewed"), item(2), item(3, "reviewed"), item(4, "rejected")]
    share = review_share([i for i in items if i["label_status"] != "rejected"])
    assert share == {"reviewed": 2, "total": 3, "share": pytest.approx(2 / 3)}


def test_file_is_written_atomically_and_keeps_other_items_byte_identical(tmp_path):
    items = [item(1), item(2), item(3)]
    p = write(tmp_path, items)
    run(tmp_path, ["s", "a", "q"])
    rows = reload(p)
    assert rows[0] == items[0] and rows[2] == items[2] and rows[1]["label_status"] == "reviewed"
    assert not list(tmp_path.glob("*.tmp"))
