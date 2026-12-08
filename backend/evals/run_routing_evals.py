"""Run the routing evals against the real model:  python -m evals.run_routing_evals [--min-pass 0.9]

Prints every miss with what was expected, so each failure becomes a general
improvement (a clearer principle in a prompt, a better tool description), never
a special case for that request. Exit code 1 when the pass rate is below the bar.
"""
from __future__ import annotations

import argparse
import sys

from evals.routing import load_cases, run


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-pass", type=float, default=0.9, help="required pass rate, 0-1 (default 0.9)")
    args = parser.parse_args(argv)

    import quick_chat

    quick_chat._answer_cache.clear()
    report = run(load_cases(), quick_chat.quick_answer)
    for r in report["results"]:
        mark = "ok  " if r["passed"] else "MISS"
        extra = f"  ({r['error']})" if r["error"] else ""
        print(f"{mark} expected {r['expect']:<4} got {r['got']:<5} {r['seconds']:>5}s  {r['request']}{extra}")
    print(f"\nPassed {report['passed']}/{report['total']} ({report['rate']:.0%}). "
          + ", ".join(f"{kind}: {v['passed']}/{v['total']}" for kind, v in report["by_expect"].items()))
    return 0 if report["rate"] >= args.min_pass else 1


if __name__ == "__main__":
    sys.exit(main())
