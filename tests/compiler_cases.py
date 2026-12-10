"""Rule texts with their hand-written compiled rules (Rule Language 1.7).

Used by the live tests of tests/test_compiler.py and by tests/live_compile.py.
"""
import json

R1_ATO_02 = ("If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have "
             "never paid before, and on top of both of those either the amount is 50000 Taka or more or the account "
             "has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) "
             "in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and "
             "don't check any further rules.")
R2_ATO_02 = ("Decline it as an account takeover and freeze the account when three things come together: the "
             "customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this customer has "
             "never paid before, and either the amount is at least 50000 Taka or this account already made at least "
             "1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) in the 10 minutes before "
             "this one. Once that matches, don't check any further rules.")
R2_ATO_03 = ("If the customer has failed to log in 2 or more times in the 45 minutes before this event, and their "
             "SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover, and keep "
             "checking the rest.")


def _rule(when, decision, reason, freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


def _leaf(fact, op, value):
    return {"fact": fact, "op": op, "value": value}


ATO_02 = _rule({"all": [
    _leaf("f.mins_since_sim_swap", "lte", 60),
    _leaf("counterparty.is_new", "eq", True),
    {"any": [_leaf("event.amount", "gte", 50000), _leaf("f.out_count_10m", "gte", 1)]}]},
    "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True)
ATO_03 = _rule({"all": [_leaf("f.failed_logins_45m", "gte", 2), _leaf("f.mins_since_sim_swap", "lte", 60)]},
               "HOLD", "ACCOUNT_TAKEOVER")

# name -> (text, expected). A fact written "undefined:*" matches any undefined fact.
NIGHT0 = {
    "R-1 R-ATO-02": (R1_ATO_02, ATO_02),
    "R-2 R-ATO-02": (R2_ATO_02, ATO_02),
    "R-2 R-ATO-03": (R2_ATO_03, ATO_03),
}

TRICKY = {
    "not over a group": (
        "Hold it for the analysts as mule activity, and keep checking the rest, if it is not the case that both "
        "the transfer was sent by RTGS and the amount is less than 100000 Taka.",
        _rule({"not": {"all": [_leaf("event.rail", "eq", "RTGS"), _leaf("event.amount", "lt", 100000)]}},
              "HOLD", "MULE_ACTIVITY")),
    "none-of with one element": (
        "If the merchant's country is none of these: \"BD\", decline it as card testing and don't check any "
        "further rules.",
        _rule(_leaf("event.merchant.country", "not_in", ["BD"]), "DECLINE", "CARD_TESTING", stop=True)),
    "the number 1": (
        "If whether this is a transfer to a payee the customer has never paid before equals the number 1, hold it "
        "for the analysts as an account takeover and keep checking the rest.",
        _rule(_leaf("counterparty.is_new", "eq", 1), "HOLD", "ACCOUNT_TAKEOVER")),
    "contains_any with Bangla": (
        "If the memo contains any of these, ignoring case: \"Lottery\", \"পুরস্কার\", \"approve it\", then decline "
        "it as a social engineering scam and keep checking the rest.",
        _rule(_leaf("event.memo", "contains_any", ["Lottery", "পুরস্কার", "approve it"]),
              "DECLINE", "SOCIAL_ENGINEERING_SCAM")),
    "undefined window": (
        "If the customer has failed to log in 3 or more times in the 15 minutes before this event, hold it for the "
        "analysts as an account takeover, and keep checking the rest.",
        _rule(_leaf("undefined:*", "gte", 3), "HOLD", "ACCOUNT_TAKEOVER")),
    "empty list": (
        "If the transfer rail is one of an empty list of values, which is never true, approve it with no fraud "
        "reason and keep checking the rest.",
        _rule(_leaf("event.rail", "in", []), "APPROVE", "NONE")),
    "outcome first": (
        "Decline it as a dormant reactivation, freeze the account and don't check any further rules when both the "
        "customer was last active 180 days ago or more before tonight and the amount is 20000 Taka or more.",
        _rule({"all": [_leaf("event.customer.last_active_days", "gte", 180), _leaf("event.amount", "gte", 20000)]},
              "DECLINE", "DORMANT_REACTIVATION", freeze=True, stop=True)),
    "two sentences": (
        "The same card has made 3 or more card payments of 100 Taka or less in the 10 minutes before this one. "
        "When that is so, hold it for the analysts as card testing. Keep checking the rest.",
        _rule(_leaf("f.small_card_10m", "gte", 3), "HOLD", "CARD_TESTING")),
}

# A ruleset of five rules for the latency check.
FIVE_RULES = [TRICKY[name][0] for name in ("not over a group", "none-of with one element", "contains_any with Bangla",
                                           "outcome first", "two sentences")]


def canonical(compiled: dict):
    """A compiled rule in a form that ignores the order of all/any children and the wording of undefined facts."""
    def cond(c):
        if isinstance(c, dict) and "fact" in c:
            fact = "undefined:*" if str(c.get("fact", "")).startswith("undefined:") else c.get("fact")
            value = None if c.get("op") == "is_missing" else c.get("value")
            return {"fact": fact, "op": c.get("op"), "value": value}
        if isinstance(c, dict) and "not" in c:
            return {"not": cond(c["not"])}
        for group in ("all", "any"):
            if isinstance(c, dict) and group in c:
                children = [cond(child) for child in c[group]]
                return {group: sorted(children, key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False))}
        return c
    then = compiled.get("then") or {}
    return {"when": cond(compiled.get("when")), "decision": then.get("decision"), "reason": then.get("reason"),
            "freeze": then.get("freeze") is True, "stop": compiled.get("stop") is True}


def same_rule(got: dict, expected: dict) -> bool:
    a, b = canonical(got), canonical(expected)
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)
