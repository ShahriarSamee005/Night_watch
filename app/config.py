"""Constants and policy flags.

Every A10 assumption (docs/phase.md) is one flag here or one function named
below. If the organisers answer one of them, change it in that one place.
"""
import os

# --- Timing (Problem Statement 6.2, 12) ------------------------------------
REQUEST_TIMEOUT_S = 8.0          # grader's per-request limit
MAX_REQUEST_WAIT_S = 6.0         # hard guard: no held-back request waits past this
DEFAULT_GAP_TIMEOUT_MS = 1500    # used only if config.gap_timeout_ms is unusable

# --- Rule compiler (Phase 4) -----------------------------------------------
COMPILE_BUDGET_S = 6.5           # whole ruleset, all providers
LLM_PROVIDER_TIMEOUT_S = 3.5     # one provider attempt
LLM_ORDER = [p.strip() for p in os.environ.get("LLM_ORDER", "gemini,groq").split(",") if p.strip()]
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "")
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "")

# --- A10 assumptions -------------------------------------------------------
# Several non-stop rules match: most severe decision wins, reasons of all
# matched rules in evaluation order, duplicates removed. -> combine_matches()
MULTI_MATCH_POLICY = "most_severe"
DECISION_SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}

# Duplicate payload comparison ignores these top-level keys. -> payload_equal()
PAYLOAD_IGNORED_KEYS = ("received_at",)

# A default HOLD uses hold capacity like any HOLD. -> pipeline._decide_money()
DEFAULT_HOLD_USES_CAPACITY = True

# Two more assumptions need no flag; each is one place in pipeline.py:
# - A default DECLINE never freezes (only a matched DECLINE rule can).
# - A FRAUD verdict on a transfer we never processed has no effect. -> _apply_verdict()

# Dev and tests only: a JSON file of pre-compiled rule texts to preload.
RULE_FIXTURES = os.environ.get("NIGHTWATCH_RULE_FIXTURES", "")
