"""Score the agent's first decision (answer in words, or hand to the desktop agent)
against evals/routing_cases.json.

This tests the *model's judgment* through the real quick_chat path, so it needs
a configured provider key and is run by hand (evals/run_routing_evals.py), not
in the unit-test suite. Cases are never read by the agent itself.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

CASES_FILE = Path(__file__).with_name("routing_cases.json")


def load_cases(path: Path = CASES_FILE) -> list[dict]:
    return json.loads(Path(path).read_text(encoding="utf-8"))["cases"]


def run(cases: list[dict], answer: Callable[..., dict]) -> dict:
    """``answer`` has quick_answer's signature. Returns per-case results and a summary."""
    results = []
    for case in cases:
        started = time.monotonic()
        try:
            reply = answer(case["request"], None, route=True)
            got = reply.get("route") or "chat"
            error = "the model was unavailable" if reply.get("failed") else None
        except Exception as exc:  # a crash is a failure of that case, not of the run
            got, error = "error", f"{type(exc).__name__}: {exc}"
        results.append({**case, "got": got, "passed": got == case["expect"] and error is None,
                        "seconds": round(time.monotonic() - started, 2), "error": error})
    passed = sum(r["passed"] for r in results)
    by_expect = {}
    for kind in ("task", "chat"):
        group = [r for r in results if r["expect"] == kind]
        by_expect[kind] = {"passed": sum(r["passed"] for r in group), "total": len(group)}
    return {"results": results, "passed": passed, "total": len(results),
            "rate": passed / len(results) if results else 0.0, "by_expect": by_expect}
