"""Constants and policy flags.

Every A10 assumption (docs/phase.md) is one flag here or one function named
below. If the organisers answer one of them, change it in that one place.
"""
import os
from pathlib import Path


def _load_dotenv() -> None:
    """Local runs only: read KEY=VALUE lines of a .env next to the project. Real env vars win."""
    path = Path(__file__).resolve().parent.parent / ".env"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

# --- Timing (Problem Statement 6.2, 12) ------------------------------------
REQUEST_TIMEOUT_S = 8.0          # grader's per-request limit
MAX_REQUEST_WAIT_S = 6.0         # hard guard: no held-back request waits past this
DEFAULT_GAP_TIMEOUT_MS = 1500    # used only if config.gap_timeout_ms is unusable

# --- Rule compiler -----------------------------------------------------------
COMPILE_BUDGET_S = 6.5           # whole ruleset, all providers and retries
COMPILE_REPLY_BY_S = 7.3         # and never later than this after the request arrived (gap waits count)
LLM_PROVIDER_TIMEOUT_S = 3.5     # one provider attempt
LLM_MIN_ATTEMPT_S = 0.7          # do not start an attempt with less time than this left
LLM_MAX_REPLIES = 2              # parsed replies per ruleset: the first ask and one re-ask with the problem list
LLM_COOLDOWN_RATE_LIMIT_S = 20.0     # after a 429 that does not say how long to wait
LLM_COOLDOWN_CONFIG_S = 60.0         # after 400/401/403/404: wrong key, model or request
LLM_COOLDOWN_TIMEOUT_S = 15.0        # after no reply in time
LLM_COOLDOWN_ERROR_S = 1.5           # after any other failure (a 503 is often gone a moment later)
LLM_MAX_TRIES_PER_MODEL = 2          # per ruleset


def _secret(*variables: str) -> str:
    """The first of these environment variables that is set. Later names are accepted spellings."""
    for variable in variables:
        for name in (variable, variable.upper(), variable.lower()):
            value = os.environ.get(name, "").strip()
            if value:
                return value
    return ""


def _names(variable: str, default: str) -> list[str]:
    raw = os.environ.get(variable, "").strip() or default
    return [name.strip() for name in raw.split(",") if name.strip()]


# Provider kinds in the order to try them. Each kind tries its models in the order listed;
# every model has its own free-tier rate-limit bucket, so a 429 on one moves on to the next.
LLM_ORDER = [name.lower() for name in _names("LLM_ORDER", "groq,gemini")]
GROQ_API_KEY = _secret("GROQ_API_KEY", "GROQ_KEY")
GROQ_MODELS = _names("GROQ_MODEL", "openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b")
GROQ_REASONING_EFFORT = os.environ.get("GROQ_REASONING_EFFORT", "").strip()     # empty = chosen per model
GEMINI_API_KEY = _secret("GEMINI_API_KEY", "GEMINI_KEY", "GOOGLE_API_KEY")
GEMINI_MODELS = _names("GEMINI_MODEL", "gemini-3.5-flash-lite,gemini-3-flash-preview,gemini-3.1-flash-lite")
# Sent only when set. The current Flash-Lite models ignore temperature and already think minimally.
GEMINI_TEMPERATURE = os.environ.get("GEMINI_TEMPERATURE", "").strip()
GEMINI_THINKING_LEVEL = os.environ.get("GEMINI_THINKING_LEVEL", "").strip()     # e.g. minimal, low
GEMINI_THINKING_BUDGET = os.environ.get("GEMINI_THINKING_BUDGET", "").strip()   # 2.5 models only, e.g. 0

# --- A10 assumptions -------------------------------------------------------
# Several non-stop rules match: most severe decision wins, reasons of the
# matched rules with that decision in evaluation order, duplicates removed.
# -> combine_matches()
MULTI_MATCH_POLICY = "most_severe"
DECISION_SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}

# Duplicate payload comparison ignores these top-level keys. -> payload_equal()
PAYLOAD_IGNORED_KEYS = ("received_at",)

# A default HOLD uses hold capacity like any HOLD. -> pipeline._decide_money()
DEFAULT_HOLD_USES_CAPACITY = True

# Two more assumptions need no flag; each is one place in pipeline.py:
# - A default DECLINE never freezes (only a matched DECLINE rule can).
# - A FRAUD verdict on a transfer we never processed has no effect. -> _apply_verdict()
