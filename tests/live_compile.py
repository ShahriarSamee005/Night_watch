"""Live check of the rule compiler against the real providers.

    python -m tests.live_compile                 every provider that has a key, one at a time
    python -m tests.live_compile --only groq
    python -m tests.live_compile --latency-runs 3

Prints, per provider: the compiled Night 0 rules next to the published JSON,
pass/fail for the eight tricky texts, and the latency of a five-rule ruleset.
Each ruleset is one call, as in the service. Needs GEMINI_API_KEY and/or
GROQ_API_KEY in the environment or in .env.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import time

from app import compiler, config
from app.compiler import llm
from tests import compiler_cases as cases


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


async def _compile(texts: list[str]) -> tuple[dict, float]:
    for text in texts:
        compiler._cache.pop(compiler._text_key(text), None)
    loop = asyncio.get_running_loop()
    started = time.perf_counter()
    await compiler._ensure_compiled(texts, loop.time() + config.COMPILE_BUDGET_S)
    return {text: compiler.cache_get(text) for text in texts}, time.perf_counter() - started


async def _report(group: dict, title: str, show_json: bool) -> tuple[int, float]:
    got, seconds = await _compile([text for text, _ in group.values()])
    print(f"\n  {title}: one call, {seconds * 1000:.0f} ms")
    passed = 0
    for label, (text, expected) in group.items():
        ok = got[text] is not None and cases.same_rule(got[text], expected)
        passed += ok
        print(f"    {'PASS' if ok else 'FAIL'}  {label}")
        if show_json or not ok:
            print(f"          got       {_dump(cases.canonical(got[text])) if got[text] else 'nothing'}")
            print(f"          expected  {_dump(cases.canonical(expected))}")
    return passed, seconds


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", choices=["gemini", "groq"])
    parser.add_argument("--latency-runs", type=int, default=2)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):          # Bangla values on a Windows console
        stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format="      %(name)s %(message)s")

    names = [name for name in ("groq", "gemini") if args.only in (None, name)]
    names = [name for name in names
             if (config.GROQ_API_KEY if name == "groq" else config.GEMINI_API_KEY)]
    if not names:
        print("No API key found. Put GEMINI_API_KEY and/or GROQ_API_KEY in .env or the environment.")
        return 2

    failures = 0
    for name in names:
        config.LLM_ORDER[:] = [name]
        llm._cooldown_until.clear()
        models = config.GROQ_MODELS if name == "groq" else config.GEMINI_MODELS
        print(f"\n===== {name} ({', '.join(models)}) =====")
        passed, _ = await _report(cases.NIGHT0, "Night 0 rules R-1 and R-2", show_json=True)
        failures += len(cases.NIGHT0) - passed
        passed, _ = await _report(cases.TRICKY, "Eight tricky texts", show_json=False)
        failures += len(cases.TRICKY) - passed
        print(f"    {passed} of {len(cases.TRICKY)} tricky texts pass on {name}")

        worst = 0.0
        for run in range(args.latency_runs):
            got, seconds = await _compile(cases.FIVE_RULES)
            done = sum(rule is not None for rule in got.values())
            worst = max(worst, seconds)
            print(f"\n  five-rule ruleset, run {run + 1}: {seconds * 1000:.0f} ms, {done} of 5 compiled")
        print(f"  worst case for five rules on {name}: {worst * 1000:.0f} ms (limit {config.COMPILE_BUDGET_S} s)")
    await llm.close()
    print(f"\n{'ALL PASS' if failures == 0 else f'{failures} FAILED'}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
