"""One conversation: research once, then one simple step per turn until fixed, done or escalated.

    ask(question)     -> Orchestrator plans (Manual + Web agents in parallel)
                      -> guardrail cuts unsafe steps
                      -> Simplifier/Critic write step 1
    answer(worked?)   -> guardrail decides: fixed / done / next / retry / escalate
                      -> Simplifier/Critic write the next step, or Techie tells her who to call
    message(text)     -> Listener reads what she typed: yes / no / lost / new problem / a question.
                         "Lost" adds a detour step to get her back on track.

Every function takes an optional listener, which receives each agent event as it happens.
"""

from typing import Callable

from agents import Runner

from . import config, guardrails, memory
from .agents_def import HOOKS, Ctx, Critique, Plan, Reading, Simple, critic, listener, orchestrator, simplifier
from .state import Attempt, Session

Listener = Callable[[dict], None] | None


def _family(profile: dict) -> str:
    f = profile["family"]
    return f["name"] + (f" at {f['phone']}" if f.get("phone") else "")


def _escalate(s: Session, profile: dict, reason: str) -> None:
    tried = list(dict.fromkeys(a.technical.rstrip(". ") for a in s.attempts if a.outcome))
    s.status = "escalated"
    s.escalation_reason = reason
    s.message = (
        f"Let's stop here. You did everything right, and this needs a person to look at it. "
        f"Please call {_family(profile)} and tell them: \"{s.problem or s.question}\"."
    )
    s.family_summary = (f"{s.problem or s.question} ({s.device_name or 'no device matched'}). "
                        f"Stopped because {reason}. "
                        + (f"Already tried: {'; '.join(tried)}." if tried else "Nothing tried yet."))
    s.log("Guardrail", "escalate", reason)
    memory.add_history(s.user, {"problem": s.problem or s.question, "device": s.device_id,
                                "outcome": f"escalated: {reason}", "steps_tried": len(tried)})


def _finish(s: Session, status: str) -> None:
    s.status = status
    s.message = "Wonderful, it worked! You did that yourself." if status == "fixed" else \
        "That's everything. You did it! Well done."
    memory.add_history(s.user, {"problem": s.problem, "device": s.device_id, "outcome": status,
                                "steps_tried": len(s.attempts)})


async def _simplify(ctx: Ctx, retry: bool, context_note: str = "") -> str:
    """Generator/Critic loop for the current step. Code checks run first, then the Critic."""
    s = ctx.session
    step = s.plan[s.cursor]
    earlier = "\n".join(f"- {a.said} -> {a.outcome or 'no answer'}" + (f" ({a.note})" if a.note else "")
                        for a in s.attempts[-4:]) or "- this is the first step"
    prompt = (f"Device: {s.device_name}\nHer question: {s.question}\n"
              f"Technical step {s.cursor + 1} of {len(s.plan)}: {step}\n"
              f"What she has done so far:\n{earlier}\n"
              + (f"{context_note}\n" if context_note else "")
              + ("This is a RETRY: she could not do it last time. Explain it differently.\n" if retry else ""))
    feedback = ""
    draft = ""
    for round_ in range(config.MAX_REWRITES + 1):
        r = await Runner.run(simplifier, prompt + feedback, context=ctx, hooks=HOOKS, max_turns=2)
        draft = r.final_output_as(Simple).message.strip()
        problems = guardrails.check_message(draft)
        if problems:
            ctx.log("Guardrail", "rejected", {"draft": draft, "problems": problems})
        else:
            c = await Runner.run(critic, f"Technical step: {step}\nInstruction for her: {draft}", context=ctx,
                                 hooks=HOOKS, max_turns=2)
            verdict = c.final_output_as(Critique)
            problems = [] if verdict.ok else verdict.problems or ["not clear enough"]
            ctx.log("Critic", "approved" if not problems else "rejected",
                    {"round": round_ + 1, "draft": draft, "problems": problems})
        if not problems:
            return draft
        feedback = f"\nYour last try was: \"{draft}\"\nFix these problems: {'; '.join(problems)}\n"
    # Out of rewrites: send the last draft if it passes the hard safety check, otherwise the plan
    # step itself, which already passed cut_plan.
    return draft if not guardrails.unsafe_reason(draft) else step


async def _show_step(ctx: Ctx, retry: bool = False, context_note: str = "") -> None:
    s = ctx.session
    s.tries = s.tries + 1 if retry else 1
    said = await _simplify(ctx, retry, context_note)
    s.attempts.append(Attempt(step=s.cursor + 1, technical=s.plan[s.cursor], said=said))
    s.message = said


async def ask(user: str, question: str, on_event: Listener = None) -> Session:
    profile = memory.profile(user)
    s = Session(user=user, question=question)
    s.listener = on_event
    ctx = Ctx(session=s, profile=profile)

    if danger := guardrails.danger_in(question):
        s.problem = question
        _escalate(s, profile, danger)
        s.save()
        return s

    result = await Runner.run(orchestrator, question, context=ctx, hooks=HOOKS, max_turns=10)
    plan = result.final_output_as(Plan)
    s.device_id, s.device_name, s.kind, s.problem = plan.device_id, plan.device_name, plan.kind, plan.problem
    s.sources = plan.sources + ([f"saved guide {ctx.guide_used}"] if ctx.guide_used else [])

    safe, cut_reason = guardrails.cut_plan([p.action for p in plan.steps])
    s.plan = safe
    s.checks = [p.check_fixed for p in plan.steps[:len(safe)]]
    if s.kind == "howto" and s.checks:
        s.checks = [False] * len(s.checks)  # every how-to step asks "were you able to do that?"
    s.escalation_reason = cut_reason  # used if she gets to the end of the safe steps
    if cut_reason:
        s.log("Guardrail", "cut_plan", cut_reason)

    if plan.needs_person_now:
        _escalate(s, profile, plan.reason or "it sounds like it needs a repair")
    elif not s.plan:
        _escalate(s, profile, cut_reason or "we could not find safe, simple steps for this")
    else:
        await _show_step(ctx)
    s.save()
    return s


async def _answer(s: Session, profile: dict, worked: bool, note: str) -> None:
    ctx = Ctx(session=s, profile=profile)
    if s.attempts:
        s.attempts[-1].outcome = "worked" if worked else "didnt"
        s.attempts[-1].note = note
    if note and not worked:
        # Remember what trips her up, so future explanations avoid it.
        memory.add_note(s.user, f"Had trouble with: {s.attempts[-1].said if s.attempts else s.question} ({note})")

    d = guardrails.decide(s, worked, note)
    if d.action != "escalate":  # _escalate logs its own entry
        s.log("Guardrail", d.action, d.reason)
    if d.action in ("fixed", "done"):
        _finish(s, d.action)
    elif d.action == "escalate":
        _escalate(s, profile, d.reason)
    elif d.action == "retry":
        await _show_step(ctx, retry=True)
    else:
        s.cursor += 1
        await _show_step(ctx)


def _load(session_id: str, on_event: Listener) -> Session | None:
    s = Session.load(session_id)
    if s is not None:
        s.listener = on_event
    return s


async def answer(session_id: str, worked: bool, note: str = "", on_event: Listener = None) -> Session | None:
    s = _load(session_id, on_event)
    if s is None or s.status != "active":
        return s
    await _answer(s, memory.profile(s.user), worked, note)
    s.save()
    return s


async def message(session_id: str, text: str, on_event: Listener = None) -> Session | None:
    """She typed something instead of tapping Yes / No."""
    s = _load(session_id, on_event)
    if s is None:
        return None
    if s.status != "active":
        return await ask(s.user, text, on_event)  # the last problem is over: this is a new one
    profile = memory.profile(s.user)

    if danger := guardrails.danger_in(text):
        _escalate(s, profile, danger)
        s.save()
        return s

    ctx = Ctx(session=s, profile=profile)
    current = s.attempts[-1].said if s.attempts else s.plan[s.cursor]
    r = await Runner.run(listener, f"Device: {s.device_name}\nGoal: {s.question}\n"
                                   f"Step she was given: {current}\n"
                                   f"(Technical version: {s.plan[s.cursor]})\nShe typed: {text}",
                         context=ctx, hooks=HOOKS, max_turns=2)
    reading = r.final_output_as(Reading)

    if reading.intent == "new_problem":
        s.status = "done"
        s.log("Listener", "new_problem", text)
        s.save()
        return await ask(s.user, text, on_event)

    if reading.intent in ("yes", "no"):
        await _answer(s, profile, reading.intent == "yes", text if reading.intent == "no" else "")

    elif reading.intent == "lost":
        if s.attempts:
            s.attempts[-1].outcome, s.attempts[-1].note = "didnt", text
        memory.add_note(s.user, f"Got lost on '{current}': ended up in {reading.where_she_is or 'the wrong place'}")
        s.detours += 1
        detour = reading.detour_step.strip()
        why = guardrails.unsafe_reason(detour) if detour else "no safe way back was found"
        if s.detours > config.MAX_DETOURS or why:
            _escalate(s, profile, f"she got lost {s.detours} times" if not why else why)
        else:
            # Insert the detour before the step she was on, then carry on from there.
            s.plan.insert(s.cursor, detour)
            s.checks.insert(s.cursor, False)
            s.log("Guardrail", "detour", {"where": reading.where_she_is, "step": detour})
            await _show_step(Ctx(session=s, profile=profile),
                             context_note=f"She got lost: she is in {reading.where_she_is}. "
                                          "Start by kindly telling her where she is, then the one action.")

    else:  # chat: answer her, and keep the same step
        s.message = (reading.reply.strip() + "\n\n" + current).strip()

    s.save()
    return s
