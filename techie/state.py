"""Session state: the plan, which steps she has tried, and what happened. Agents never edit it;
only code in flow.py does, so the guardrail always decides from facts."""

import uuid
from dataclasses import asdict, dataclass, field

from . import store


@dataclass
class Attempt:
    step: int
    technical: str
    said: str
    outcome: str = ""  # "", "worked" or "didnt"
    note: str = ""


@dataclass
class Session:
    user: str
    question: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    device_id: str = ""
    device_name: str = ""
    kind: str = "broken"  # "broken" (troubleshooting) or "howto"
    problem: str = ""
    plan: list[str] = field(default_factory=list)  # technical steps, simplest first
    checks: list[bool] = field(default_factory=list)  # per step: ask "is it fixed?" (True) or "did you do it?"
    expects: list[str] = field(default_factory=list)  # per step: what she should see right after it
    tests: list[str] = field(default_factory=list)  # per step: how she tests a fix ("Is there a picture now?")
    depths: list[int] = field(default_factory=list)  # per step: 0 = as planned, 1+ = broken down after she was stuck
    device_kind: str = ""  # phone, tv... decides how to ask what she sees
    screen: str = ""  # the last screen she actually described
    choices: list[dict] = field(default_factory=list)  # for "which device?": her devices to pick from
    sources: list[str] = field(default_factory=list)
    cursor: int = 0  # index into plan of the step she is on
    tries: int = 0  # times she has been shown the current step
    attempts: list[Attempt] = field(default_factory=list)
    status: str = "active"  # active, needs_device, fixed, done, escalated
    message: str = ""  # the last thing Techie said to her
    escalation_reason: str = ""
    family_summary: str = ""  # what to tell family when it escalates
    detours: int = 0  # times she got lost and needed a step to get back on track
    trace: list[dict] = field(default_factory=list)  # what each agent did, for debugging and evals

    def log(self, agent: str, event: str, detail="") -> None:
        """Record what an agent did. If the page is watching (self.listener), it sees it live."""
        entry = {"agent": agent, "event": event, "detail": detail}
        self.trace.append(entry)
        listener = getattr(self, "listener", None)  # a plain attribute, so it is never saved
        if listener:
            listener(entry)

    def save(self) -> None:
        store.write_json(f"sessions/{self.id}.json", asdict(self))

    @staticmethod
    def load(session_id: str) -> "Session | None":
        raw = store.read_json(f"sessions/{store.slug(session_id)}.json", None)
        if raw is None:
            return None
        raw["attempts"] = [Attempt(**a) for a in raw.get("attempts", [])]
        return Session(**raw)

    def asks_fixed(self) -> bool:
        """After the current step, is the question 'is it working now?' rather than 'did you do it?'"""
        return self.kind == "broken" and bool(self.checks) and self.checks[self.cursor]

    def public(self) -> dict:
        """What the API returns: no trace unless asked."""
        question = None
        if self.status == "active":
            test = self.tests[self.cursor] if self.cursor < len(self.tests) else ""
            if self.asks_fixed() and test:
                question = test
            elif self.device_kind in ("phone", "tablet", "computer"):
                question = "Tell me what you see on the screen now."
            else:
                question = "Tell me what happens now. What do you see?"
        return {
            "session_id": self.id,
            "status": self.status,
            "message": self.message,
            "question": question,  # what the Yes / No buttons answer
            "device": self.device_name,
            "kind": self.kind,
            "step": self.cursor + 1 if self.status == "active" else None,
            "steps_planned": len(self.plan),
            "sources": self.sources,
            "escalation_reason": self.escalation_reason or None,
            "family_summary": self.family_summary or None,
            "choices": self.choices if self.status == "needs_device" else [],
        }
