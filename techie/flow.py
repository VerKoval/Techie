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

import re
from typing import Callable

from agents import Runner

from . import config, guardrails, memory, phone_basics
from .agents_def import (HOOKS, Breakdown, Ctx, Critique, Plan, Reading, Simple, breakdown_agent, critic, listener,
                         orchestrator, simplifier)
from .state import Attempt, Session

Listener = Callable[[dict], None] | None


def _family(profile: dict) -> str:
    f = profile["family"]
    return f["name"] + (f" at {f['phone']}" if f.get("phone") else "")


RING_Q = re.compile(r"\b(ring\w*|call(s|ing|ed)?|sound|hear|quiet|loud|volume|silent)\b", re.I)
VOLUME_STEP = re.compile(r"\bvolume\b.{0,40}\b(button|key)\b|\b(button|key)\b.{0,40}\bvolume\b|volume up|"
                         r"top (half|part) of the .{0,30}button", re.I)
SCREENISH = re.compile(r"is the screen on|screen (is )?(on|dark)\b|screen lights up|\bunlock|to open (your|her|the) phone|"
                       r"type the code|ask her what she sees|wake (up )?the (phone|screen)", re.I)
OFF = re.compile(r"\b(off|black|dark|blank|dead|nothing|not on|isn'?t on|won'?t (turn|come) on|"
                 r"(don'?t|do not) know how to turn)\b", re.I)
PHONE_OFF = re.compile(r"\b(phone|screen) (is |was |went |has gone |turned )?(still )?(off|black|dark|blank|dead)\b|"
                       r"turn (on )?my phone( on)?|my phone on\b|(phone|screen) (won'?t|doesn'?t|isn'?t) (turn|come|go) on", re.I)
# The screen with all the little pictures. Anything else she describes on a lit, unlocked screen
# (names, a chat, a video, one app) means she is inside an app.
ON = re.compile(r"\b(pictures|apps|icons?|little|squares|home screen|main screen)\b", re.I)
LOCKED = re.compile(r"\b(time|clock|date|lock(ed)?|unlock|swipe|slide|code|pin|password|passcode|pattern|"
                    r"fingerprint|face|numbers|notifications?)\b", re.I)
NO_CODE = re.compile(r"\b(don'?t|do not|can'?t|cannot) (know|remember)\b|\bforgot\b", re.I)


def _insert(s: Session, at: int, steps: list[str]) -> None:
    depth = s.depths[s.cursor] if s.cursor < len(s.depths) else 0
    for k, st in enumerate(steps):
        for lst, val in ((s.plan, st), (s.checks, False), (s.expects, ""), (s.tests, ""), (s.depths, depth)):
            lst.insert(at + k, val)


async def _screen(ctx: "Ctx", profile: dict, text: str) -> bool:
    """Getting her phone on and open, in code: the screen check, waking it, unlocking it.
    Returns True if it handled her message."""
    s = ctx.session
    device = memory.device(s.user, s.device_id) or {}
    cur = s.plan[s.cursor]
    nxt = s.plan[s.cursor + 1] if s.cursor + 1 < len(s.plan) else ""
    wake, unlock = phone_basics.wake_step(device), phone_basics.unlock_step(device)

    def done(note: str, insert: list[str] = (), skip: int = 0) -> None:
        if s.attempts:
            s.attempts[-1].outcome = "worked"
        if insert:
            _insert(s, s.cursor + 1, list(insert))
        s.log("Guardrail", "screen", {"said": text, "next": note})
        s.cursor += 1 + skip

    asking = guardrails.WHERE.search(text) or re.search(r"\bwhich\b|\?\s*$", text, re.I)
    tip = phone_basics.explain(cur, device) if asking else ""
    if tip:
        # "Which button?": answer it and repeat the step. Don't count it as done.
        said = s.attempts[-1].said if s.attempts else cur
        s.message = f"{tip}\n\n{said}"
        s.log("Guardrail", "explain", {"said": text, "tip": tip})
        return True

    if cur == phone_basics.SCREEN_CHECK:
        if OFF.search(text) and not ON.search(text):
            done("turn it on", [wake, unlock])
        elif ON.search(text):
            s.screen = "the screen with all the little pictures"
            done("already open")
        elif LOCKED.search(text):
            done("unlock it", [unlock])
        elif re.search(r"\b(yes|on|lit|bright|working)\b", text, re.I) and len(text.split()) <= 6:
            # "It's on": good, but which screen? Ask before giving any step.
            s.message = ("Good. What do you see on it? For example: the time and date, "
                         "or lots of little pictures.")
            s.log("Guardrail", "screen", {"said": text, "next": "ask what she sees"})
            return True
        else:
            # The screen is on and she describes something else ("a bunch of names"): she is inside
            # an app. Go back to the screen with all the little pictures (on a Samsung: the circle
            # at the bottom middle), then carry on as planned.
            done("inside an app: go to the home screen", [phone_basics.home_step(device)])
    elif phone_basics.is_home(cur) and (ON.search(text) or re.fullmatch(
            r"\W*(ok(ay)?|done|yes|did it|i did( it)?|pressed( it)?|i pressed( it)?)\W*", text, re.I)):
        # She pressed the circle and sees the little pictures (her "pictures" are the home
        # screen, not her photos): carry on with the plan.
        s.screen = "the screen with all the little pictures"
        done("on the home screen")
    elif phone_basics.is_wake(cur) or phone_basics.is_hold(cur):
        if OFF.search(text) and not (ON.search(text) or LOCKED.search(text)):
            if phone_basics.is_hold(cur):
                _escalate(s, profile, "her phone would not turn on, even holding the button (it may need charging)")
                return True
            done("hold the button", [phone_basics.hold_step(device)])
        elif ON.search(text) and phone_basics.is_unlock(nxt):
            done("already open", skip=1)
        else:
            done("unlock it")
    elif phone_basics.is_unlock(cur):
        if re.search(r"\b(code|pin|password|passcode|pattern|numbers)\b", text, re.I):
            done("type her code", [phone_basics.CODE])
        elif OFF.search(text) and not ON.search(text):
            _insert(s, s.cursor, [wake])
            s.log("Guardrail", "screen", {"said": text, "next": "wake it again"})
        else:
            done("open")
    elif cur == phone_basics.CODE:
        if NO_CODE.search(text):
            _escalate(s, profile, "she doesn't remember the code to open her phone")
            return True
        done("open")
    else:
        return False
    if s.cursor >= len(s.plan):
        _finish(s, "done")
    else:
        await _show_step(ctx)
    return True


def _escalate(s: Session, profile: dict, reason: str, advice: str = "") -> None:
    tried = list(dict.fromkeys(a.technical.rstrip(". ") for a in s.attempts if a.outcome))
    s.status = "escalated"
    s.escalation_reason = reason
    s.message = (
        (f"{advice}\n\n" if advice else "")
        + "Let's stop here. "
        + ("You did the right thing asking me first. " if advice else "You did everything right, and this needs a person to look at it. ")
        + f"Please call {_family(profile)} and tell them: \"{s.problem or s.question}\"."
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
    device = memory.device(s.user, s.device_id)
    model = (f" (model: {memory.describe(device)}; use it to describe the right buttons for her "
             "system version, but don't say it)") if device else ""
    prompt = (f"Device: {s.device_name}{model}\nHer question: {s.question}\n"
              f"Technical step {s.cursor + 1} of {len(s.plan)}: {step}\n"
              f"What she has done so far:\n{earlier}\n"
              + (f"{context_note}\n" if context_note else "")
              + ("This is a RETRY: she could not do it last time. Explain it differently.\n" if retry else ""))
    if phone_basics.is_basic(step) and not guardrails.check_message(step):
        ctx.log("Simplifier", "phone basics", {"step": step})
        return step if step.endswith(("?", "!", ".")) else step + "."
    if device and device.get("kind") == "phone":
        prompt += phone_basics.guide_text(device) + "\n"
    feedback = ""
    draft = ""
    passed_hard = ""  # the latest draft that passed the code checks (only the Critic objected)
    for round_ in range(config.MAX_REWRITES + 1):
        r = await Runner.run(simplifier, prompt + feedback, context=ctx, hooks=HOOKS, max_turns=2)
        draft = r.final_output_as(Simple).message.strip()
        problems = guardrails.check_message(draft)
        if problems:
            ctx.log("Guardrail", "rejected", {"draft": draft, "problems": problems})
        else:
            passed_hard = draft
            level = "DETAILED" if (s.depths[s.cursor] if s.cursor < len(s.depths) else 0) else "BRIEF"
            c = await Runner.run(critic, f"Level: {level}\nTechnical step: {step}\nInstruction for her: {draft}",
                                 context=ctx,
                                 hooks=HOOKS, max_turns=2)
            verdict = c.final_output_as(Critique)
            problems = [] if verdict.ok else verdict.problems or ["not clear enough"]
            ctx.log("Critic", "approved" if not problems else "rejected",
                    {"round": round_ + 1, "draft": draft, "problems": problems})
        if not problems:
            return draft
        feedback = f"\nYour last try was: \"{draft}\"\nFix these problems: {'; '.join(problems)}\n"
    # Out of rewrites: the latest draft that passed the code checks, or failing that the plan step
    # itself (one action, already through cut_plan).
    return passed_hard or guardrails.plainify(step)


async def _show_step(ctx: Ctx, retry: bool = False, context_note: str = "") -> None:
    s = ctx.session
    s.tries = s.tries + 1 if retry else 1
    said = await _simplify(ctx, retry, context_note)
    s.attempts.append(Attempt(step=s.cursor + 1, technical=s.plan[s.cursor], said=said))
    s.message = said


ASK_DEVICE = (
    "Before we start, which {kind} is this about? If you know the name, type it here, "
    "for example {example}. It is often written on the back or on the box. "
    "You can also press the + on the left. If you don't know, just type \"I don't know\"."
)
KIND_WORD = {"tv": "TV", "phone": "phone", "tablet": "tablet", "computer": "computer", "router": "internet box"}
EXAMPLE = {"phone": '"Samsung J2" or "iPhone 8"', "tv": '"Samsung TV" or "LG TV"', "tablet": '"iPad" or "Galaxy Tab"',
           "computer": '"Dell laptop" or "MacBook"', "router": '"Xfinity box"'}
# Which kind of device her question is about, from her words. Checked in order: WhatsApp and calls
# mean a phone even if she also says "picture".
KIND_RX = [
    ("tv", re.compile(r"\b(tv|television|telly|remote|channels?|netflix|roku|cable box)\b", re.I)),
    ("tablet", re.compile(r"\b(tablet|ipad|kindle)\b", re.I)),
    ("computer", re.compile(r"\b(computer|laptop|pc|mac|email|e-mail|printer)\b", re.I)),
    ("router", re.compile(r"\b(internet|wi-?fi|router|modem)\b", re.I)),
    ("phone", re.compile(r"\b(phone|cell|mobile|iphone|android|whatsapp|text(s|ing)?|calls?|ring(s|ing)?|"
                         r"facetime|messages?)\b", re.I)),
]
BRANDS = re.compile(r"\b(samsung|galaxy|apple|iphone|ipad|lg|sony|roku|tcl|vizio|hisense|google|pixel|motorola|"
                    r"moto|nokia|oneplus|xiaomi|huawei|panasonic|philips|amazon|fire tv|dell|hp|lenovo|macbook)\b", re.I)


def _which_kind(question: str) -> str:
    return next((k for k, rx in KIND_RX if rx.search(question)), "")


def _device_label(d: dict) -> str:
    return f"{d['brand']} {d['model']}" if d["model"] != d["kind"] else f"{d['brand']} {KIND_WORD.get(d['kind'], d['kind'])}"


GENERIC_NAMES = {"phone", "my phone", "your phone", "tv", "my tv", "your tv", "tablet", "computer", "device"}


def _mentions(question: str, d: dict) -> bool:
    q = question.lower()
    name = (d.get("name") or "").strip().lower()
    nick = name if name and name not in GENERIC_NAMES else ""
    return any(w and w.lower() in q for w in (d["model"] if d["model"] != d["kind"] else "", f"{d['brand']} ", nick))


def _ask_which(s: Session, profile: dict, kind: str) -> bool:
    """Decide in code whether to ask which device first. True if it asked."""
    word = KIND_WORD.get(kind, "device")
    same = [d for d in profile["devices"] if d["kind"] == kind] if kind else []
    named = [d for d in same if _mentions(s.question, d)]
    if len(named) == 1:
        return False  # she named one of hers
    if named:
        same = named  # e.g. "my Samsung" and she has two Samsung phones: ask between those
    elif kind and BRANDS.search(s.question):
        return False  # she named one that isn't saved: the Orchestrator saves it
    if len(same) > 1 or (kind and not same) or not profile["devices"]:
        s.status = "needs_device"
        # Her own nickname for each device ("Grandma's phone"), not the brand. Two with the same
        # nickname get the model added so she can tell them apart.
        names = [(d.get("name") or "").strip() or _device_label(d) for d in same]
        s.choices = [{"id": d["id"], "kind": d["kind"],
                      "label": n if names.count(n) == 1 else f"{n} ({d['model'] if d['model'] != d['kind'] else d['brand']})"}
                     for d, n in zip(same, names)]
        if s.choices:
            s.choices.append({"id": "other", "label": f"A different {word}", "kind": kind})
            s.message = f"Which {word} is this about?"
        else:
            s.message = ASK_DEVICE.format(kind=word if kind else "phone or TV",
                                          example=EXAMPLE.get(kind, EXAMPLE["phone"]))
        s.log("Guardrail", "needs_device", {"kind": kind, "choices": [c["label"] for c in s.choices]})
        return True
    return False


QUICK_CHECK = re.compile(r"\b(silent|vibrat\w*|mute\w*|sound mode|do not disturb|focus|ring/silent|ring switch|"
                         r"silent switch|airplane mode|flight mode)\b", re.I)


def _obviousness(fix) -> float:
    """The model's how_likely, plus a small code-enforced boost for quick checks she can see at a
    glance (silent, mute, Do not disturb), capped below the most obvious fix (score 10)."""
    score = float(fix.how_likely)
    if QUICK_CHECK.search(fix.name) and score < 9.5:
        score = min(score + 1.5, 9.5)
    return score


async def ask(user: str, question: str, on_event: Listener = None, skip_device_check: bool = False) -> Session:
    profile = memory.profile(user)
    s = Session(user=user, question=question)
    s.listener = on_event
    ctx = Ctx(session=s, profile=profile)

    danger, advice = guardrails.her_words(question)
    if danger:
        s.problem = question
        _escalate(s, profile, danger, advice)
        s.save()
        return s

    # Instructions depend on her exact model: if it isn't clear which one, ask first.
    # Her answer goes to message().
    if not skip_device_check and _ask_which(s, profile, _which_kind(question)):
        s.save()
        return s

    result = await Runner.run(orchestrator, question, context=ctx, hooks=HOOKS, max_turns=10)
    plan = result.final_output_as(Plan)
    s.device_id, s.kind, s.problem = plan.device_id, plan.kind, plan.problem
    device = next((d for d in ctx.profile["devices"] if d["id"] == plan.device_id), None)
    s.device_kind = device["kind"] if device else ""
    # "your phone", never "your Samsung J2 phone".
    s.device_name = f"your {KIND_WORD.get(s.device_kind, s.device_kind)}" if device else plan.device_name
    s.sources = plan.sources + ([f"saved guide {ctx.guide_used}"] if ctx.guide_used else [])

    # One action per step: split "do X, then Y" in code. The last part keeps the step's check.
    # Fixes are tried most likely / most obvious first: the model scores them, code orders them.
    fixes = sorted(plan.fixes, key=lambda f: -_obviousness(f)) if plan.kind == "broken" else plan.fixes
    s.log("Orchestrator", "fix_order", [f"{f.how_likely}: {f.name}" for f in fixes])
    steps = []
    for f in fixes:
        fix_steps = []
        # One action per step: split "do X, then Y" in code.
        for p in f.steps:
            parts = guardrails.split_action(p.action)
            fix_steps += [p.model_copy(update={"action": a, "check_fixed": False, "test": "", "expect_to_see": ""})
                          for a in parts[:-1]] + [p.model_copy(update={"action": parts[-1]})]
        if fix_steps and plan.kind == "broken":
            # Only the last step of a fix asks "is it fixed?"; everything before it is getting there.
            last = fix_steps[-1]
            fix_steps = [x.model_copy(update={"check_fixed": False}) for x in fix_steps[:-1]] + [
                last.model_copy(update={"check_fixed": True,
                                        "test": last.test or f"Is {s.device_name or 'it'} working now?"})]
        steps += fix_steps
    if device and device["kind"] == "phone":
        # The system checks the screen, wakes and unlocks the phone itself (see _screen).
        steps = [x for x in steps if not SCREENISH.search(x.action)] or steps
    if device and device["kind"] == "phone" and steps:
        blank = steps[0].model_copy(update={"action": "", "check_fixed": False, "expect_to_see": "", "test": ""})
        ring = phone_basics.ringtone_steps(device)
        has_ring = any(re.search(r"three .{0,15}dots|\bringtone\b.{0,20}\b(bar|slider)", x.action, re.I) for x in steps)
        if ring and RING_Q.search(question) and not has_ring:
            # On newer Samsungs the side button changes media volume: open the full panel and
            # turn up "Ringtone". The last of these keeps the fix's "is it fixed?" test.
            k = next((i for i, x in enumerate(steps) if VOLUME_STEP.search(x.action)), None)
            if k is not None:
                old_step = steps[k]
                steps[k:k + 1] = ([blank.model_copy(update={"action": a}) for a in ring[:-1]]
                                  + [old_step.model_copy(update={"action": ring[-1]})])
        # First confirm what is on her screen: it may be off or locked.
        steps.insert(0, blank.model_copy(update={"action": phone_basics.SCREEN_CHECK}))
    safe, cut_reason = guardrails.cut_plan([p.action for p in steps])
    s.plan = safe
    kept = steps[:len(safe)]
    s.checks = [p.check_fixed for p in kept]
    s.expects = [p.expect_to_see for p in kept]
    s.tests = [p.test for p in kept]
    s.depths = [0] * len(kept)
    if s.kind == "howto" and s.checks:
        s.checks = [False] * len(s.checks)  # how-to steps ask what she sees, not "is it fixed?"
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


# ---------------------------------------------------------------- changing the subject

SWITCH = re.compile(r"^\W*(?:ok(?:ay)?|so|oh|hmm|um)?[\s,.!]*(never ?mind|forget (?:it|that|about (?:it|that))|"
                    r"actually|instead|something else|(?:a )?(?:different|another|new|other) (?:question|problem|thing|issue)|"
                    r"change of plans?|stop that|let'?s do something else)\b[\s,.!:-]*", re.I)
FRESH = re.compile(r"^\W*(how (?:do|can|would|should) i|why (?:does|is|isn'?t|won'?t|can'?t|doesn'?t|do|is there)|"
                   r"what (?:do|should) i do|can you help|could you help|help me|i (?:want|need|would like) to|"
                   r"is there a way|my (?:\w+ ){0,2}(?:won'?t|isn'?t|doesn'?t|is not|does not|stopped|keeps|has no|makes no))\b", re.I)
POINTS_BACK = re.compile(r"\b(it|that|this|there|them|those|these|the button|the picture|the bar|the circle|the dots)\b", re.I)
OTHER_KIND = {
    "tv": re.compile(r"\b(tv|television|telly|remote)\b", re.I),
    "phone": re.compile(r"\b(phone|cell|mobile|iphone|whatsapp|texts?)\b", re.I),
    "tablet": re.compile(r"\b(tablet|ipad)\b", re.I),
    "computer": re.compile(r"\b(computer|laptop|pc|mac|email)\b", re.I),
    "router": re.compile(r"\b(router|wi-?fi|internet)\b", re.I),
}
PROBLEM = re.compile(r"\b(won'?t|isn'?t|doesn'?t|not|no|broken|stopped|how|help|want|need|can'?t|keeps)\b", re.I)


def _new_topic(s: Session, text: str) -> str | None:
    """In code: is she changing the subject? Returns the new question ("" if she only said
    "never mind"), or None if she is still on this one. The Listener's new_problem is the backup."""
    t = text.strip()
    if m := SWITCH.match(t):
        return t[m.end():].strip()
    # A question about a different kind of device: "my TV won't turn on" during a phone problem.
    mine = s.device_kind or ""
    for kind, rx in OTHER_KIND.items():
        if kind != mine and rx.search(t) and PROBLEM.search(t) and not (mine and OTHER_KIND.get(mine, re.compile("$^")).search(t)):
            return t
    # A fresh question that doesn't point back at the step ("how do I make a video call?",
    # not "how do I find it?").
    if FRESH.match(t) and not guardrails.WHERE.search(t) and not POINTS_BACK.search(t) and len(t.split()) >= 4:
        return t
    return None


async def _switch(s: Session, new: str, on_event: Listener) -> Session:
    s.log("Guardrail", "new topic", {"from": s.question, "to": new or "(stopped)"})
    memory.add_history(s.user, {"problem": s.problem or s.question, "device": s.device_id,
                                "outcome": "she changed the subject", "steps_tried": s.cursor})
    s.status = "done"
    if not new:
        s.message = "Okay, we can stop there. What would you like help with?"
        s.save()
        return s
    s.save()
    return await ask(s.user, new, on_event)


async def message(session_id: str, text: str, on_event: Listener = None) -> Session | None:
    """She typed what she sees (or anything else). The Listener works out which screen she is on,
    tells her, and the plan moves on, adapts, detours or stops."""
    s = _load(session_id, on_event)
    if s is None:
        return None
    if s.status in ("needs_device", "active"):
        new = _new_topic(s, text)
        # A device name ("Samsung S24", "my old phone") is an answer to "which device?", not a new topic.
        if new is not None and not (s.status == "needs_device" and new and not FRESH.match(new) and not SWITCH.match(text)):
            danger, advice = guardrails.her_words(text)
            if not danger:
                return await _switch(s, new, on_event)
    if s.status == "needs_device":
        # Her answer to "which device is this?".
        choice = next((c for c in s.choices if text.strip().lower() in (c["id"].lower(), c["label"].lower())), None)
        if choice and choice["id"] == "other":
            # A device that isn't saved yet: ask for its name, then the Orchestrator saves it.
            word = KIND_WORD.get(choice["kind"], "device")
            s.choices = []
            s.message = ASK_DEVICE.format(kind=word, example=EXAMPLE.get(choice["kind"], EXAMPLE["phone"]))
            s.log("Guardrail", "needs_device", {"kind": choice["kind"], "choices": []})
            s.save()
            return s
        unknown = re.search(r"\b(don'?t|do not|dont) know|not sure|no idea\b", text, re.I)
        if choice:
            d = memory.device(s.user, choice["id"])
            question = f"{s.question}\nThis is about her device id={choice['id']} ({memory.describe(d)})."
        else:
            question = s.question if unknown else f"{s.question}\nMy device: {text}"
        s.status = "done"
        s.save()
        return await ask(s.user, question, on_event, skip_device_check=True)
    if s.status != "active":
        return await ask(s.user, text, on_event)  # the last problem is over: this is a new one
    profile = memory.profile(s.user)

    unlocking = bool(s.plan) and s.cursor < len(s.plan) and phone_basics.is_screen_step(s.plan[s.cursor])
    danger, advice = guardrails.her_words(text, unlocking=unlocking)
    if danger:
        _escalate(s, profile, danger, advice)
        s.save()
        return s

    ctx = Ctx(session=s, profile=profile)
    device = memory.device(s.user, s.device_id)
    if s.device_kind == "phone" and s.cursor < len(s.plan):
        if await _screen(ctx, profile, text):
            s.save()
            return s
        if PHONE_OFF.search(text) and not re.search(r"turn on|won'?t turn|dead|charg", s.question, re.I):
            # "My phone is still off" in the middle of a task: get the screen on first, then carry on.
            _insert(s, s.cursor, [phone_basics.wake_step(device or {}), phone_basics.unlock_step(device or {})])
            s.log("Guardrail", "screen", {"said": text, "next": "turn it on first"})
            await _show_step(ctx)
            s.save()
            return s
    model = memory.describe(device) or s.device_name
    current = s.attempts[-1].said if s.attempts else s.plan[s.cursor]
    expect = s.expects[s.cursor] if s.cursor < len(s.expects) else ""
    test = s.tests[s.cursor] if s.asks_fixed() and s.cursor < len(s.tests) else ""
    r = await Runner.run(listener, f"Device: {model}\nGoal: {s.question}\n"
                                   f"Step she was given: {current}\n"
                                   f"(Technical version: {s.plan[s.cursor]})\n"
                                   f"She should now see: {expect or 'not known'}\n"
                                   + (f"This step is a test: {test}\n" if test else "")
                                   + "Steps from here:\n" + "\n".join(
                                       f"{k}. {st}" for k, st in enumerate(s.plan[s.cursor:s.cursor + 8], 1)) + "\n"
                                   + f"Last screen she described: {s.screen or 'none yet'}\n"
                                   + f"She typed: {text}",
                         context=ctx, hooks=HOOKS, max_turns=2)
    reading = r.final_output_as(Reading)
    s.log("Listener", "reading", {"intent": reading.intent, "described": reading.described_screen,
                                  "screen": reading.screen, "hint": reading.hint})
    # Only say where she is when she actually described it, and in plain words.
    confirm = reading.confirm.strip() if reading.described_screen else ""
    if guardrails.check_message(confirm):
        confirm = ""
    if reading.described_screen and reading.screen:
        s.screen = reading.screen
    if reading.hint:
        memory.add_note(s.user, f"Tip from her: {reading.hint}")

    if reading.intent in ("chat", "on_track") and guardrails.WHERE.search(text) and not reading.described_screen:
        # "Where is that on the screen?" / "I don't see it": she needs smaller steps to find it,
        # starting from the screen with all the little pictures, not a chatty answer.
        s.log("Guardrail", "stuck", {"why": "she asked where it is", "said": text})
        reading.intent = "stuck"

    LOOK = re.compile(r"^(look|check|find|search)\b", re.I)
    SEARCH = re.compile(r"^(look|check|find|search|slide|scroll|flip|swipe|keep sliding|press the home|open the list|"
                        r"touch the .{0,30}\bapps\b|tap the .{0,30}\bapps\b)", re.I)
    NOTHING = re.compile(r"\b(nothing( (changed?|happen(ed|s)?|different))?|no change|same (thing|screen|as before)|"
                         r"didn'?t (do|change) anything|still the same)\b", re.I)
    cur = s.plan[s.cursor]
    if NOTHING.search(text) and not s.asks_fixed() and not reading.described_screen:
        if phone_basics.is_home(cur):
            # Pressing the button at the bottom changed nothing: she was already on that screen.
            s.log("Guardrail", "already there", {"said": text})
            reading.intent, reading.next_step = "on_track", 2
        elif reading.intent == "on_track":
            reading.intent = "stuck"  # the step didn't do what it should: help her, don't move on

    if (reading.intent == "stuck" and SEARCH.match(cur) and s.cursor + 2 < len(s.plan)
            and SEARCH.match(s.plan[s.cursor + 1])):
        # "I don't see Messages" while looking or flipping pages: she did look. The next step is the
        # next place to look (the next page, the list of all of them), so move on instead of repeating.
        s.log("Guardrail", "next place to look", {"said": text})
        reading.intent = "on_track"
        reading.next_step = 2

    if (reading.intent == "stuck" and SEARCH.match(s.plan[s.cursor]) and not LOOK.match(s.plan[s.cursor])
            and s.cursor + 1 < len(s.plan) and not SEARCH.match(s.plan[s.cursor + 1])):
        # She flipped through the pages and still can't find it: the next place is the list of all
        # of them, added once. Breaking the step down again would only restart the search.
        device = memory.device(s.user, s.device_id) or {}
        iphone = "apple" in (device.get("brand", "") + s.device_name).lower()
        extra = ("Keep sliding your finger from right to left until the last page, where everything is "
                 "in groups, and look there" if iphone else
                 'Touch the picture with the word "Apps" under it, to see all of them, and look there')
        if not any('"Apps"' in x or "last page" in x or "see all of them" in x for x in s.plan):
            depth = s.depths[s.cursor] if s.cursor < len(s.depths) else 1
            for lst, val in ((s.plan, extra), (s.checks, False), (s.expects, ""), (s.tests, ""), (s.depths, depth)):
                lst.insert(s.cursor + 1, val)
            s.log("Guardrail", "next place to look", {"step": extra})
            reading.intent = "on_track"
            reading.next_step = 2

    if reading.intent == "chat":
        reply = reading.reply.strip()
        if reply and not guardrails.check_message(reply):
            s.message = f"{reply}\n\n{current}"
            s.save()
            return s
        reading.intent = "stuck"  # an answer we can't say plainly: break the step down instead

    if reading.intent == "new_problem":
        s.status = "done"
        s.save()
        return await ask(s.user, text, on_event)

    if reading.intent == "not_fixed" and not s.asks_fixed():
        # "I did it but it's still black" on a preparation step (e.g. unplugging): she did the step,
        # and the fix it prepares for comes next. Only a test step can be "not fixed".
        reading.intent = "on_track"
    remaining = len(s.plan) - s.cursor
    if reading.intent == "on_track" and 2 < reading.next_step <= remaining:
        # She is already past some steps (e.g. she found "Gallery" without the search steps): skip them.
        if s.attempts:
            s.attempts[-1].outcome = "worked"
        s.log("Listener", "skip", {"from": s.cursor + 1, "to": s.cursor + reading.next_step})
        s.cursor += reading.next_step - 1
        await _show_step(ctx)
    elif reading.intent in ("on_track", "fixed"):
        await _answer(s, profile, True, "")
    elif reading.intent == "not_fixed":
        await _answer(s, profile, False, text)

    elif reading.intent == "stuck":
        await _break_down(s, profile, text, reading.hint, model)

    elif reading.intent == "different_place":
        # She is somewhere else that also works (e.g. Google Photos instead of Gallery):
        # the rest of the plan is rewritten from there, through the same safety cut.
        if s.attempts:
            s.attempts[-1].outcome, s.attempts[-1].note = "worked", text
        safe, cut_reason = guardrails.cut_plan(
            [a for x in reading.new_steps if x.strip() for a in guardrails.split_action(x.strip())])
        if not safe:
            _escalate(s, profile, cut_reason or "we could not find safe steps from where she is")
        else:
            n = len(safe)
            keep = s.cursor + 1
            s.plan = s.plan[:keep] + safe
            s.checks = s.checks[:keep] + ([False] * (n - 1) + [s.kind == "broken"])
            s.expects = s.expects[:keep] + [""] * n
            s.tests = s.tests[:keep] + [""] * n
            s.depths = s.depths[:keep] + [0] * n
            if cut_reason:
                s.escalation_reason = cut_reason
            s.log("Guardrail", "replan", {"screen": reading.screen, "steps": safe})
            s.cursor += 1
            await _show_step(ctx, context_note=f"She is in {reading.screen}.")

    elif reading.intent == "lost":
        if s.attempts:
            s.attempts[-1].outcome, s.attempts[-1].note = "didnt", text
        memory.add_note(s.user, f"Got lost on '{current}': ended up in {reading.screen or 'the wrong place'}")
        s.detours += 1
        detour = reading.detour_step.strip()
        why = guardrails.unsafe_reason(detour) if detour else "no safe way back was found"
        if s.detours > config.MAX_DETOURS or why:
            _escalate(s, profile, f"she got lost {s.detours} times" if not why else why)
        else:
            # Insert the detour before the step she was on, then carry on from there.
            depth = s.depths[s.cursor] if s.cursor < len(s.depths) else 0
            for lst, val in ((s.plan, detour), (s.checks, False), (s.expects, ""), (s.tests, ""),
                             (s.depths, max(depth, 1))):
                lst.insert(s.cursor, val)
            s.log("Guardrail", "detour", {"where": reading.screen, "step": detour})
            await _show_step(ctx, context_note=f"She got lost: she is in {reading.screen}.")

    if confirm and s.message and s.status == "active":
        s.message = f"{confirm}\n\n{s.message}"
    s.save()
    return s


async def _break_down(s: Session, profile: dict, text: str, hint: str, model: str) -> None:
    """She is stuck on a step: replace it with smaller steps (one level more detailed), up to
    MAX_DEPTH levels. Past that, call family."""
    ctx = Ctx(session=s, profile=profile)
    depth = s.depths[s.cursor] if s.cursor < len(s.depths) else 0
    if s.attempts:
        s.attempts[-1].outcome, s.attempts[-1].note = "didnt", text
    if depth >= config.MAX_DEPTH:
        _escalate(s, profile, f"she was still stuck on '{s.plan[s.cursor]}' after it was broken down {depth} times")
        return
    device = memory.device(s.user, s.device_id) or {}
    j = s.cursor + 1
    if depth > 0:
        while j < len(s.plan) and s.depths[j] == depth:
            j += 1
    app = phone_basics.app_in(s.plan[j - 1]) or phone_basics.app_in(s.plan[s.cursor])
    if (s.device_kind or device.get("kind")) == "phone" and app and not any(phone_basics.is_basic(x) for x in s.plan):
        # Finding an app on her phone: use the written guide for her model, not a guess.
        steps = phone_basics.find_app_steps(device, app)
        if (s.screen or "").startswith("the screen with all the little pictures"):
            steps = steps[1:]  # she's already there: start by looking
        i, n = s.cursor, len(steps)
        s.plan[i:j] = steps
        s.checks[i:j] = [False] * (n - 1) + [s.checks[j - 1]]
        s.tests[i:j] = [""] * (n - 1) + [s.tests[j - 1] if j - 1 < len(s.tests) else ""]
        s.expects[i:j] = [""] * (n - 1) + [s.expects[j - 1] if j - 1 < len(s.expects) else ""]
        s.depths[i:j] = [depth + 1] * n
        s.log("Breakdown", "phone basics", {"app": app, "steps": steps})
        await _show_step(ctx)
        return
    r = await Runner.run(breakdown_agent,
                         f"Device: {model}\nGoal: {s.question}\nStep she could not do: {s.plan[s.cursor]}\n"
                         f"Where she is: {s.screen or 'not known'}\nWhat she said: {text}\n"
                         + (f"Her hint: {hint}\n" if hint else "")
                         + (phone_basics.guide_text(device) + "\n" if (s.device_kind or device.get("kind")) == "phone" else "")
                         + "What we know about her:\n" + "\n".join(profile["notes"][-6:]),
                         context=ctx, hooks=HOOKS, max_turns=2)
    subs = r.final_output_as(Breakdown).steps
    subs = [x.model_copy(update={"action": a, "expect_to_see": x.expect_to_see if k == len(parts) - 1 else ""})
            for x in subs if x.action.strip()
            for parts in [guardrails.split_action(x.action.strip())] for k, a in enumerate(parts)]
    safe, cut_reason = guardrails.cut_plan([x.action for x in subs])
    if not safe:
        _escalate(s, profile, cut_reason or "we could not break this step down safely")
        return
    n, i = len(safe), s.cursor
    # A step that was already broken down is replaced together with the rest of its group, so the
    # smaller steps are never duplicated.
    j = i + 1
    if depth > 0:
        while j < len(s.plan) and s.depths[j] == depth:
            j += 1
    # The step that finishes the job (e.g. "Open Gallery") always stays last, so finding the thing
    # never skips doing it. It keeps the group's check, so a fix is still tested.
    final = s.plan[j - 1]
    s.plan[i:j] = safe + [final]
    s.checks[i:j] = [False] * n + [s.checks[j - 1]]
    s.tests[i:j] = [""] * n + [s.tests[j - 1] if j - 1 < len(s.tests) else ""]
    s.expects[i:j] = [x.expect_to_see for x in subs[:n]] + [s.expects[j - 1] if j - 1 < len(s.expects) else ""]
    s.depths[i:j] = [depth + 1] * (n + 1)
    s.log("Breakdown", "split", {"level": depth + 1, "steps": safe})
    await _show_step(ctx)
