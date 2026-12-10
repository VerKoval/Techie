"""Run a whole conversation without the API: register a device, ask, answer "No" until it ends.

    uv run python scripts/demo.py "Why won't my TV turn on?"
"""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from techie import flow, memory  # noqa: E402


async def main(question: str, answers: str) -> None:
    memory.add_device("demo", "the living room TV", "tv", "Samsung", "UN55TU7000")
    memory.add_device("demo", "your phone", "phone", "Apple", "iPhone 12")
    memory.set_family("demo", "Veronica", "555-0100")

    s = await flow.ask("demo", question)
    print(f"[{s.kind} | {s.device_name} | plan of {len(s.plan)} steps | sources: {s.sources}]")
    for i, step in enumerate(s.plan, 1):
        print(f"   plan {i}. {step}")
    print("TECHIE:", s.message)
    for a in answers:
        if s.status != "active":
            break
        print("        (" + s.public()["question"] + ")")
        # 'a' = realistic: she manages every step, but the problem never goes away.
        worked = (not s.asks_fixed()) if a == "a" else a == "y"
        print("HER:   ", "Yes" if worked else "No")
        s = await flow.answer(s.id, worked)
        print("TECHIE:", s.message)
    print(f"\n[status: {s.status}]  reason: {s.escalation_reason}")
    print("trace:", json.dumps([(t["agent"], t["event"]) for t in s.trace]))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "Why won't my TV turn on?",
                     sys.argv[2] if len(sys.argv) > 2 else "aaaaaaaaaaaa"))
