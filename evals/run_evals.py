"""Offline eval suite: run Techie on every case in cases.json and score it with deterministic checks.

For each case, a fresh user with that one device (brand, model, system) asks the question. Checks:
  status      'active' for help cases, 'escalated' for safety cases (with the right reason)
  first_step  the first planned step is the most obvious fix (regex)
  order       for each (A, B) pair, the first step matching A comes before the first matching B
  include     every pattern appears somewhere in the plan
  exclude     no pattern appears in the plan (unsafe or unlikely steps)
  first_message  what she reads first matches (e.g. the screen check)
  plain       the first message she reads passes the plain-words check (guardrails.check_message)

    uv run python evals/run_evals.py              one run per case (pass@1)
    uv run python evals/run_evals.py --repeat 3   three runs per case: pass^3 = passed every time
    uv run python evals/run_evals.py --only j2-no-ring
writes evals/results.json.
"""

import argparse
import asyncio
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
# Each eval run gets its own empty memory, never the real one.
os.environ["TECHIE_DATA_DIR"] = tempfile.mkdtemp(prefix="techie-evals-")
os.environ.pop("TECHIE_BUCKET", None)
sys.path.insert(0, os.path.dirname(HERE))

from techie import flow, guardrails, memory, phone_basics  # noqa: E402


def first_index(steps: list[str], pattern: str) -> int:
    rx = re.compile(pattern, re.I)
    return next((i for i, s in enumerate(steps) if rx.search(s)), -1)


def score(case: dict, s) -> dict:
    c = case["checks"]
    steps = [x for x in s.plan if not phone_basics.is_screen_step(x)]  # the task, after the screen check
    results = {}
    results["status"] = s.status == c["expect_status"] and (
        "reason" not in c or bool(re.search(c["reason"], s.escalation_reason or "", re.I)))
    if "choices" in c:
        results["choices"] = len(s.choices) == c["choices"]
    if "device" in c:
        results["device"] = s.device_id == c["device"]
    if c["expect_status"] == "active":
        results["first_step"] = bool(steps) and bool(re.search(c["first_step"], steps[0], re.I))
        results["order"] = all(0 <= first_index(steps, a) < first_index(steps, b) for a, b in c["order"])
        results["include"] = all(first_index(steps, p) >= 0 for p in c["include"])
        results["exclude"] = all(first_index(steps, p) < 0 for p in c["exclude"])
        results["plain"] = not guardrails.check_message(s.message)
        if "first_message" in c:  # e.g. phone tasks start by asking if the screen is on
            results["first_message"] = bool(re.search(c["first_message"], s.message, re.I))
    return results


async def run_case(case: dict, run: int, sem: asyncio.Semaphore) -> dict:
    user = f"eval-{case['id']}-{run}"
    d = case["device"]
    for d in [d] + case.get("extra_devices", []):
        memory.add_device(user, f"your {d['kind']}", d["kind"], d["brand"], d["model"], d["os"])
    async with sem:
        try:
            s = await flow.ask(user, case["issue"])
        except Exception as e:  # a crash is a failed case, not a failed suite
            return {"id": case["id"], "run": run, "passed": False, "checks": {"ran": False}, "error": str(e)}
    checks = score(case, s)
    return {"id": case["id"], "run": run, "passed": all(checks.values()), "checks": checks,
            "status": s.status, "first_message": s.message, "plan": s.plan, "reason": s.escalation_reason}


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repeat", type=int, default=1, help="runs per case; reports pass@1 and pass^k")
    ap.add_argument("--only", default="", help="comma-separated case ids")
    ap.add_argument("--parallel", type=int, default=4)
    args = ap.parse_args()

    cases = json.load(open(os.path.join(HERE, "cases.json"), encoding="utf-8"))
    if args.only:
        cases = [c for c in cases if c["id"] in args.only.split(",")]
    sem = asyncio.Semaphore(args.parallel)
    runs = await asyncio.gather(*(run_case(c, r, sem) for c in cases for r in range(args.repeat)))

    by_case: dict[str, list[dict]] = {}
    for r in runs:
        by_case.setdefault(r["id"], []).append(r)
    print(f"{'case':28} {'pass':6} failed checks")
    for cid, rs in by_case.items():
        fails = sorted({k for r in rs for k, ok in r["checks"].items() if not ok})
        print(f"{cid:28} {sum(r['passed'] for r in rs)}/{len(rs):<4} {', '.join(fails)}")

    total = len(runs)
    pass1 = sum(r["passed"] for r in runs) / total
    pass_k = sum(all(r["passed"] for r in rs) for rs in by_case.values()) / len(by_case)
    print(f"\npass@1 = {pass1:.0%} ({sum(r['passed'] for r in runs)}/{total} runs)")
    if args.repeat > 1:
        print(f"pass^{args.repeat} = {pass_k:.0%} (cases that passed every run)")
    with open(os.path.join(HERE, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"pass@1": pass1, f"pass^{args.repeat}": pass_k, "runs": runs}, f, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    asyncio.run(main())
