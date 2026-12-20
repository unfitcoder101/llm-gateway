import pytest

from exercises._target import target

m = target("exercises.headers.my_headers", "core.headers")
OK = {"x-tenant": "t", "x-feature": "f", "x-request-id": "r"}


def test_all_present_is_fine():
    assert m.missing_header(OK) is None


@pytest.mark.parametrize("name", ["x-tenant", "x-feature", "x-request-id"])
def test_each_missing_header_is_named(name):
    h = {k: v for k, v in OK.items() if k != name}
    assert m.missing_header(h) == name


@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_blank_counts_as_missing(blank):
    assert m.missing_header({**OK, "x-feature": blank}) == "x-feature"


def test_first_missing_in_order_tenant_feature_request_id():
    assert m.missing_header({}) == "x-tenant"
    assert m.missing_header({"x-tenant": "t"}) == "x-feature"
    assert m.missing_header({"x-tenant": "t", "x-feature": "f"}) == "x-request-id"


def test_too_long():
    assert m.too_long_header(OK) is None
    assert m.too_long_header({**OK, "x-tenant": "a" * 128}) is None
    assert m.too_long_header({**OK, "x-tenant": "a" * 129}) == "x-tenant"
    assert m.too_long_header({**OK, "x-request-id": "a" * 500}) == "x-request-id"


def test_too_long_ignores_missing_headers():
    assert m.too_long_header({}) is None


def test_no_run_headers():
    assert m.run_headers(OK) == (None, None, None)


def test_run_and_step_parse():
    assert m.run_headers({"x-run-id": "run_1.a:b-c", "x-step": "7"}) == ("run_1.a:b-c", 7, None)
    assert m.run_headers({"x-run-id": "run1"}) == ("run1", None, None)
    assert m.run_headers({"x-run-id": "r", "x-step": "000042"}) == ("r", 42, None)


@pytest.mark.parametrize("rid", ["", "has space", "slash/slash", "a" * 129, "naïve"])
def test_bad_run_id(rid):
    assert m.run_headers({"x-run-id": rid}) == (None, None, "x-run-id")


@pytest.mark.parametrize("step", ["", "-1", "1.5", "abc", "1234567", " 3"])
def test_bad_step(step):
    assert m.run_headers({"x-run-id": "r", "x-step": step}) == (None, None, "x-step")


def test_step_without_run_is_an_error_on_the_run_id():
    assert m.run_headers({"x-step": "3"}) == (None, None, "x-run-id")
