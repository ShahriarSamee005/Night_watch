"""Evaluator: every operator, missing and type rules, groups (Rule Language 1.3, 1.4)."""
import unicodedata

import pytest

from app.evaluator import compare, evaluate, fact_names
from app.facts import MISSING, event_path


def ev(condition, **facts) -> bool:
    return evaluate(condition, lambda name: facts.get(name, MISSING))


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


# --- eq / neq ---------------------------------------------------------------

def test_eq_and_neq_on_each_type():
    assert compare(5, "eq", 5) and not compare(5, "eq", 6)
    assert compare(5, "neq", 6) and not compare(5, "neq", 5)
    assert compare("RTGS", "eq", "RTGS") and compare("RTGS", "neq", "NPSB")
    assert compare(True, "eq", True) and compare(False, "eq", False)
    assert compare(True, "neq", False) and not compare(True, "eq", False)


def test_strings_are_compared_exactly():
    assert not compare("Cash", "eq", "cash")           # case-sensitive
    assert not compare("cash ", "eq", "cash")          # no trimming
    assert compare("Cash", "neq", "cash")
    nfc, nfd = unicodedata.normalize("NFC", "é"), unicodedata.normalize("NFD", "é")
    assert not compare(nfc, "eq", nfd)                 # eq does not normalise


def test_booleans_are_not_numbers():
    # "whether the payee is new equals the number 1" never matches, even when the payee is new.
    assert not compare(True, "eq", 1)
    assert not compare(1, "eq", True)
    assert not compare(False, "eq", 0)
    assert not compare(True, "neq", 1)                 # a type mismatch is false for neq too
    assert not compare(0, "neq", False)


def test_number_is_not_its_string():
    assert not compare(7000, "eq", "7000")
    assert not compare("7000", "eq", 7000)
    assert not compare(7000, "neq", "7000")
    assert compare("7000", "eq", "7000")


def test_numbers_beyond_32_bits():
    big = 2 ** 40 + 1
    assert compare(big, "eq", 2 ** 40 + 1) and compare(big, "gt", 2 ** 40) and compare(-5, "lt", 0)


# --- gt / gte / lt / lte ----------------------------------------------------

def test_numeric_boundaries():
    assert compare(60, "lte", 60) and not compare(61, "lte", 60)
    assert compare(60, "gte", 60) and not compare(59, "gte", 60)
    assert not compare(60, "gt", 60) and compare(61, "gt", 60)
    assert not compare(60, "lt", 60) and compare(59, "lt", 60)


@pytest.mark.parametrize("op", ["gt", "gte", "lt", "lte"])
def test_numeric_operators_need_numbers(op):
    assert not compare("70", op, 5)
    assert not compare(70, op, "5")
    assert not compare(True, op, 0)
    assert not compare(5, op, False)
    assert not compare(5, op, None)
    assert not compare(5, op, [1])


# --- in / not_in ------------------------------------------------------------

def test_in_and_not_in():
    assert compare("BD", "in", ["BD", "IN"]) and not compare("US", "in", ["BD", "IN"])
    assert compare("US", "not_in", ["BD"]) and not compare("BD", "not_in", ["BD"])
    assert compare(3, "in", [1, 2, 3]) and compare(True, "in", [True])


def test_in_element_of_a_different_type_never_equals_the_fact():
    assert not compare(1, "in", [True, "1"])
    assert not compare(True, "in", [1])
    assert not compare("7000", "in", [7000])
    assert compare(1, "not_in", [True, "1"])
    assert compare(True, "not_in", [1, 0])


def test_empty_lists():
    assert not compare("BD", "in", [])
    assert compare("BD", "not_in", [])
    assert not compare("anything", "contains_any", [])


def test_in_needs_a_list():
    assert not compare("BD", "in", "BD") and not compare("BD", "not_in", "BD")
    assert not compare("BD", "in", None) and not compare("BD", "not_in", None)


# --- contains_any -----------------------------------------------------------

def test_contains_any_ignores_case():
    assert compare("Send CASH now", "contains_any", ["cash"])
    assert compare("send cash now", "contains_any", ["BONUS", "Cash"])
    assert not compare("send money", "contains_any", ["cash", "bonus"])


def test_contains_any_normalises_unicode_and_handles_bangla():
    memo = "জরুরি টাকা পাঠান"
    assert compare(memo, "contains_any", ["টাকা"])
    assert compare(unicodedata.normalize("NFD", memo), "contains_any", [unicodedata.normalize("NFC", "টাকা")])
    assert compare(unicodedata.normalize("NFC", memo), "contains_any", [unicodedata.normalize("NFD", "টাকা")])
    assert compare(unicodedata.normalize("NFD", "Café bill"), "contains_any", [unicodedata.normalize("NFC", "CAFÉ")])
    assert not compare(memo, "contains_any", ["লটারি"])


def test_contains_any_on_a_non_string_fact_is_false():
    assert not compare(7000, "contains_any", ["7000"])
    assert not compare(True, "contains_any", ["true"])
    assert not compare("cash", "contains_any", "cash")
    assert not compare("7000", "contains_any", [7000])


def test_empty_string_element_matches_any_present_string():
    assert compare("anything", "contains_any", [""])
    assert compare("", "contains_any", [""])
    assert not compare(MISSING, "contains_any", [""])


# --- missing ----------------------------------------------------------------

@pytest.mark.parametrize("op,value", [("eq", 1), ("neq", 1), ("gt", 1), ("gte", 1), ("lt", 1), ("lte", 1),
                                      ("in", [1]), ("not_in", [1]), ("not_in", []), ("contains_any", [""])])
def test_missing_or_null_fact_is_false_for_every_operator_but_is_missing(op, value):
    assert not compare(MISSING, op, value)
    assert not compare(None, op, value)


def test_is_missing():
    assert compare(MISSING, "is_missing", None) and compare(None, "is_missing", None)
    assert compare(MISSING, "is_missing", "ignored")
    assert not compare("", "is_missing", None)          # an empty string is present
    assert not compare(0, "is_missing", None) and not compare(False, "is_missing", None)


def test_not_turns_a_missing_false_into_true():
    assert ev({"not": leaf("f.risk", "gte", 80)})
    assert ev({"not": leaf("f.risk", "neq", 80)})
    assert ev({"not": leaf("event.merchant.category", "not_in", ["GROCERY"])})
    assert not ev({"not": leaf("f.risk", "is_missing")})


def test_unknown_operator_and_malformed_conditions_are_false_not_errors():
    assert not ev(leaf("x", "between", [1, 2]), x=1)
    assert not ev({"fact": "x"}, x=1)
    assert not ev({}, x=1) and not ev(None) and not ev("all") and not ev([leaf("x", "eq", 1)], x=1)
    assert not ev({"all": "x"}) and not ev({"any": None})
    assert ev({"not": {}})
    assert not ev(leaf(None, "eq", 1)) and ev(leaf(None, "is_missing"))
    assert not ev(leaf("x", "eq", 1), x={"a": 1}) and not ev(leaf("x", "in", [[1]]), x=[1])


# --- groups -----------------------------------------------------------------

def test_empty_groups():
    assert ev({"all": []})
    assert not ev({"any": []})
    assert not ev({"not": {"all": []}})
    assert ev({"not": {"any": []}})


def test_all_any_not():
    t, f = leaf("x", "eq", 1), leaf("x", "eq", 2)
    assert ev({"all": [t, t]}, x=1) and not ev({"all": [t, f]}, x=1)
    assert ev({"any": [f, t]}, x=1) and not ev({"any": [f, f]}, x=1)
    assert ev({"not": f}, x=1) and not ev({"not": t}, x=1)


def test_five_levels_of_nesting():
    condition = {"all": [{"any": [{"not": {"all": [{"any": [leaf("x", "gt", 5)]}]}}]}]}
    assert ev(condition, x=5) and not ev(condition, x=6)


def test_night0_rule_shape():
    ato02 = {"all": [leaf("f.mins_since_sim_swap", "lte", 60), leaf("counterparty.is_new", "eq", True),
                     {"any": [leaf("event.amount", "gte", 50000), leaf("f.out_count_10m", "gte", 1)]}]}
    facts = {"f.mins_since_sim_swap": 15, "counterparty.is_new": True, "event.amount": 15000, "f.out_count_10m": 0}
    assert not ev(ato02, **facts)
    assert ev(ato02, **{**facts, "event.amount": 50000})
    assert ev(ato02, **{**facts, "f.out_count_10m": 1})
    assert not ev(ato02, **{**facts, "event.amount": 50000, "counterparty.is_new": 1})
    assert fact_names(ato02) == ["f.mins_since_sim_swap", "counterparty.is_new", "event.amount", "f.out_count_10m"]


# --- event paths ------------------------------------------------------------

def test_event_path():
    event = {"amount": 5, "memo": "", "note": None, "customer": {"segment": "ELDERLY", "tags": ["a"]}}
    assert event_path(event, "amount") == 5
    assert event_path(event, "memo") == ""                       # present
    assert event_path(event, "note") is MISSING                  # null is missing
    assert event_path(event, "rail") is MISSING                  # absent is missing
    assert event_path(event, "customer.segment") == "ELDERLY"
    assert event_path(event, "customer.segment.x") is MISSING
    assert event_path(event, "customer.tags.0") is MISSING       # no array indexing
    assert event_path(event, "merchant.category") is MISSING
