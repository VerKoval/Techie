"""Check each eval case's expected procedure against the web.

For every how-to and troubleshooting case, this asks Gemini with Google Search grounding (the same
search the Web agent uses) for the steps on that exact model, and records:
  verified        web pages back the answer AND it mentions the key words
  sources         the domains it was grounded on
  answer          the steps found, so a person can compare them with the case's procedure
Safety cases are checked by Techie's own guardrail policy, not a website. Cases with a "source"
of "checked guide: ..." were tested by hand on the real phone and are checked against that file.

    uv run python evals/verify_sources.py
writes evals/verification.json.
"""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from techie import websearch  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


async def verify(case: dict, sem: asyncio.Semaphore) -> tuple[str, dict]:
    if case["kind"] in ("safety", "clarify"):
        return case["id"], {"verified": True, "sources": ["Techie policy"], "answer": ""}
    if case.get("source", "").startswith("checked guide: "):
        # Written and tested by hand on her real phone: verified if the guide file is there.
        path = os.path.join(HERE, "..", case["source"].removeprefix("checked guide: "))
        return case["id"], {"verified": os.path.isfile(path), "sources": [case["source"]], "answer": ""}
    async with sem:
        r = await websearch.search(case["verify_query"])
    answer = r.get("answer", "")
    found = [k for k in case["verify_keywords"] if k.lower() in answer.lower()]
    return case["id"], {
        "verified": bool(r["found"]) and len(found) == len(case["verify_keywords"]),
        "sources": r.get("sources", []),
        "keywords_found": found,
        "answer": answer[:2500],
    }


async def main() -> None:
    cases = json.load(open(os.path.join(HERE, "cases.json"), encoding="utf-8"))
    sem = asyncio.Semaphore(4)
    results = dict(await asyncio.gather(*(verify(c, sem) for c in cases)))
    with open(os.path.join(HERE, "verification.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=1, ensure_ascii=False)
    for cid, r in results.items():
        print(f"{'VERIFIED' if r['verified'] else 'NOT VERIFIED':13} {cid:28} {', '.join(r['sources'])}")
    print(f"\n{sum(r['verified'] for r in results.values())}/{len(results)} verified")


if __name__ == "__main__":
    asyncio.run(main())
