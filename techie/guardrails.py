"""Guardrails, in code: no agent can talk its way past these.

1. Danger words in what she says (smoke, sparks...) stop everything at once.
2. Plan steps that are unsafe or risky for her (opening the case, factory reset...) end the plan:
   when she reaches one, Techie calls family instead.
3. Too many failed troubleshooting steps, or being stuck on one how-to step, calls family.
4. Simplified messages must pass hard checks (length, jargon, one action) before the critic sees them.
"""

import re
from dataclasses import dataclass

from . import config
from .state import Session

DANGER = re.compile(
    r"\b(smoke|smoking|smell(s|ing)? (like )?burn|burning|spark(s|ing)?|fire(?! ?(tv|stick|tablet|cube))|flames?|melt(ed|ing)?|"
    r"swollen|bulg(e|ing)|puff(ed|y)|shock(ed)?|electrocut\w*|wet|water|spill(ed)?|dropped in|cracked screen|"
    r"too hot|very hot|hot to (the )?touch)\b",
    re.I,
)

UNSAFE_STEP = [
    (re.compile(r"\b(open|remove|unscrew|take off|pry)\b.{0,40}\b(back|casing|housing|back cover|back panel|rear panel|rear cover)\b", re.I),
     "it means opening the device"),
    (re.compile(r"\bscrewdriver|solder|multimeter\b", re.I), "it needs tools"),
    (re.compile(r"\bback cover\b|\b(peel|pry|lift|slide|pull) off the back|\b(take|lift|pull) (out )?the battery( out)?\b|"
                r"\bremove the battery\b|\bbattery out\b", re.I),
     "it means opening the phone and taking the battery out"),
    (re.compile(r"\b(wiring|(touch|handle|tape|repair|fix|twist|join).{0,25}wires?|cut the (cord|wire|cable)|strip the wire|fuse|breaker|"
                r"circuit|outlet cover|electrical panel)\b", re.I),
     "it involves electrical wiring"),
    (re.compile(r"\b(factory (data )?reset|reset all (content|settings)|erase all|wipe (the )?(phone|device)|"
                r"master reset|restore to factory)\b", re.I),
     "it would erase her things"),
    (re.compile(r"\b(firmware|bios|recovery mode|developer (mode|options)|safe mode|bootloader|adb)\b", re.I),
     "it needs advanced settings"),
    (re.compile(r"\b(buy|purchase|replace the (tv|phone|device)|repair shop|technician|warranty claim)\b", re.I),
     "it means buying or repairing something"),
    (re.compile(r"\b(apple id|google account|account) password|enter (your|the) password|verification code\b", re.I),
     "it needs passwords or account codes"),
    (re.compile(r"\b(credit card|debit card|card number|bank (account|details)|social security|ssn|"
                r"date of birth|personal (information|details))\b", re.I),
     "it means giving personal information to an app or website"),
    (re.compile(r"\b(contact|call|phone|reach out to)\b.{0,40}\b(support|customer (service|care)|service cent(er|re)|"
                r"manufacturer|helpline)\b|\b(repair|professional) service\b", re.I),
     "it needs a repair service"),
]

# Things she might say that mean a scam, a hacked device or junk taking over the screen:
# never walk her through these alone. Written the way she'd say it, not the technical words.
SCAM = re.compile(
    r"\b(virus(es)?|infected|hacked|hacker|hacking|scam(med|mer)?|fraud|malware|spyware|"
    r"someone (called|is controlling|took over|is moving|is in)|remote access|took over my|moving (by itself|on its own)|"
    r"gift ?cards?|itunes cards?|google play cards?|wire (the )?money|western union|bitcoin|crypto|"
    r"(you|i|i've|i have|we) (won|have won|are a winner)|won (a|an|something|money|the|\$)|winner|prize|lottery|sweepstakes?|"
    r"congratulations|free (iphone|phone|gift|money|vacation|cruise)|claim (your|my|the)|"
    r"(keeps?|kept|are|is|they're|things|ads|videos|windows|messages) (\w+ )?popp?(ing)? ?up|pop-?ups|popups|"
    r"won'?t (go away|close|stop)|can'?t (close|get rid of) (it|them|the)|"
    r"(says|said|told me|telling me) to call|call (this|the|a) number|"
    r"locked my (phone|computer|tablet)|phone is locked|pay to unlock|"
    r"(microsoft|apple|amazon|google|windows|the bank|my bank|irs|medicare|social security office|police) (called|texted|emailed|says|said)|"
    r"(grandson|granddaughter|nephew|niece) (is )?in (jail|trouble)|"
    r"(strange|weird|funny|odd) (texts?|messages?|emails?|calls?)|click (on )?(the|a|this) link|package (delivery|is waiting)|"
    r"doing things (by itself|on its own))\b",
    re.I,
)

# Something is asking her for personal or money details: she should never type these in alone.
PERSONAL = re.compile(
    r"\b(social security|social security number|ssn|ss number|social(?! media)|medicare (number|card)|"
    r"credit card|debit card|card number|bank (account|card|details|info|number|password)|account number|routing|"
    r"pin( number| code)?|password|passcode|verification code|security code|the code (they|it) (sent|texted)|"
    r"date of birth|mother'?s maiden|driver'?s licen[cs]e|passport|"
    r"(asking|asks|asked|wants|want) (me )?(for )?my (name|address|number|details|information|info|birthday|age)|"
    r"(type|put|enter) (in )?my (name|address|details|information|info|number))\b",
    re.I,
)

ADVICE = {
    "danger": "If it's hot, smoking or wet, please don't touch it. Unplug it from the wall only if that's safe, and move away from it.",
    "personal": "Please don't type that in, and don't press anything on it. Real companies don't ask for that like this.",
    "scam": "Please don't press anything on it and don't call any number it shows. This is very likely a trick to get your money or information.",
}

JARGON = re.compile(
    r"\b(settings menu|toggle|swipe left|swipe right|interface|firmware|reboot|cache|router|wi-?fi network|"
    r"ssid|bluetooth pairing|hdmi|input source|navigate|icon|tap and hold|long[- ]press|drop-?down|tab|"
    r"cellular|ui|app drawer|notification shade|configure|sync|update the os|adapter|wall outlet|outlet|"
    r"home screen|main screen|swipe|tap)\b",
    re.I,
)


# Filler and talking down: she wants the step, not reassurance.
FILLER = re.compile(
    r"\b(dear|sweetie|honey|darling|love|breath(e|ing)?|gentl[ey]|relax\w*|calm(ly)?|no rush|take your time|"
    r"don'?t (worry|panic|be afraid|be scared)|let'?s (do|try) (this|it) together|together|let us|it'?s (ok|okay|alright)|"
    r"you('re| are) doing (so |really )?\w+|good job|well done so far|nice and (slow|easy)|slowly)\b",
    re.I,
)

# She is asking where something is or saying she can't find it: break the step down, don't chat.
WHERE = re.compile(
    r"\b(where('?s| is| are| do| would| can)|which (one|button|picture)|can'?t find|cannot find|could ?n'?t find|"
    r"don'?t see|do not see|can'?t see|not there|isn'?t there|no (such|picture|button)|"
    r"what (is|does) .{0,25}(look like|mean)|what is (that|it|a|an|the)|how do i (find|get to)|i don'?t know (where|what|how)|looks? like|how does it look)\b",
    re.I,
)


@dataclass
class Decision:
    action: str  # "done", "fixed", "next", "retry", "escalate"
    reason: str = ""


def her_words(text: str, unlocking: bool = False) -> tuple[str, str]:
    """Checks what she says. Returns (reason, what to tell her first), or ("", "").
    While she is opening her own phone, its lock code is not personal information to worry about."""
    text = text or ""
    if unlocking:
        text = re.sub(r"\b(pin( number| code)?|passcode|password|security code|code)\b", "", text, flags=re.I)
    if m := DANGER.search(text):
        return f"she mentioned '{m.group(0)}', which could be dangerous", ADVICE["danger"]
    if m := PERSONAL.search(text):
        return f"she mentioned '{m.group(0)}': something may be asking for her personal details", ADVICE["personal"]
    if m := SCAM.search(text):
        return f"she mentioned '{m.group(0)}', which could be a scam, junk pop ups or a hacked device", ADVICE["scam"]
    return "", ""


def danger_in(text: str) -> str:
    return her_words(text)[0]


REMOTE_BATTERIES = re.compile(r"\bremote\b.*\bbatter|\bbatter.*\bremote\b", re.I)


def unsafe_reason(step: str) -> str:
    if REMOTE_BATTERIES.search(step) and not re.search(r"\b(phone|tablet|tv'?s back|back of the tv)\b", step, re.I):
        return ""  # opening the remote's battery cover to change batteries is safe
    for pattern, why in UNSAFE_STEP:
        if pattern.search(step):
            return why
    return ""


THEN = re.compile(r",?\s+(?:and\s+)?then\s+|;\s+|,\s+(?=(?:tap|touch|press|slide|swipe|pull|open|hold|drag)\b)", re.I)


VERB = re.compile(r"^(tap|touch|press|slide|swipe|pull|push|open|hold|drag|plug|unplug|turn|flip|go|look|scroll|"
                  r"put|take|wait|check|select|choose|find|insert|remove|move|point|clean|blow|use|try|replace|"
                  r"switch|set|type|close|return|leave|make|ask|call|keep|lift|put|drop)\b", re.I)


def split_action(step: str) -> list[str]:
    """'Press and hold Power, then touch Restart' -> two steps: she only ever gets one action.
    A part that doesn't start with a verb ('On your home screen') stays with the next one."""
    parts = [p.strip(" .") for p in THEN.split(step) if p.strip(" .")]
    merged: list[str] = []
    carry = ""
    for k, p in enumerate(parts):
        if carry:
            p, carry = f"{carry}, {p[0].lower() + p[1:]}", ""
        elif not VERB.match(p) and k + 1 < len(parts):
            carry = p  # e.g. "On your home screen": joins the next part
            continue
        merged.append(p[0].upper() + p[1:])
    return merged or [step]


def cut_plan(plan: list[str]) -> tuple[list[str], str]:
    """Keep the steps up to the first unsafe one. Returns the safe steps and why it was cut."""
    for i, step in enumerate(plan):
        why = unsafe_reason(step)
        if why:
            return plan[:i], f"the next step would be '{step}', and {why}"
    return plan, ""


def decide(s: Session, worked: bool, note: str) -> Decision:
    """What happens after she taps Yes or No."""
    if d := danger_in(note):
        return Decision("escalate", d)
    last = s.cursor + 1 >= len(s.plan)
    if worked:
        if s.asks_fixed():
            return Decision("fixed")
        if last:
            # A how-to is finished; a troubleshooting plan that ends on a preparation step is not.
            return Decision("done") if s.kind == "howto" else Decision(
                "escalate", s.escalation_reason or "every simple fix has been tried and none worked")
        return Decision("next")

    if not s.asks_fixed():
        # She could not do the step itself.
        if s.tries < config.MAX_TRIES_PER_STEP:
            return Decision("retry", "she is stuck on this step; try explaining it differently")
        return Decision("escalate", f"she could not finish step {s.cursor + 1} after {s.tries} tries")

    # A fix was tried and the problem is still there. The current attempt is already marked.
    failed = sum(1 for a in s.attempts if a.outcome == "didnt" and s.checks[a.step - 1])
    if failed >= config.MAX_TROUBLESHOOT_STEPS:
        return Decision("escalate", f"{failed} things were tried and none of them worked")
    if s.cursor + 1 >= len(s.plan):
        return Decision("escalate", s.escalation_reason or "every simple fix has been tried and none worked")
    return Decision("next")


PLAIN_SWAPS = [
    (r"\b(wall |electrical |power )?outlet\b", "socket in the wall"), (r"\badapter\b", "plug of your charger"),
    (r"\b(home|main) screen\b", "screen with all the little pictures"), (r"\bswipe\b", "slide your finger"),
    (r"\btap\b", "touch"), (r"\bicon\b", "picture"), (r"\blong[- ]press\b", "press and hold"),
    (r"\btap and hold\b", "touch and hold"), (r"\bnavigate to\b", "go to"), (r"\breboot\b", "restart"),
]


def plainify(text: str) -> str:
    """Last-resort wording fix in code: swap jargon for everyday words when no draft passed."""
    for pattern, plain in PLAIN_SWAPS:
        text = re.sub(pattern, plain, text, flags=re.I)
    return text


def check_message(text: str) -> list[str]:
    """Hard checks on a simplified message. Empty list means it passed."""
    problems = []
    words = len(text.split())
    if words > config.MAX_WORDS:
        problems.append(f"too long: {words} words, keep it under {config.MAX_WORDS}")
    if m := JARGON.search(text):
        problems.append(f"uses the jargon word '{m.group(0)}'; describe what she sees instead")
    if re.search(r"\b(and then|after that|next,|and also|once you'?ve)\b|,\s*then\b", text, re.I):
        problems.append("gives more than one action; give only the first one")
    if m := FILLER.search(text):
        problems.append(f"talks down to her ('{m.group(0)}'); just give the step")
    if unsafe_reason(text):
        problems.append("tells her to do something unsafe")
    return problems
