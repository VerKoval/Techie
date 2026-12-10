"""The five agents.

  Orchestrator   routes the question to one of her devices and a question type, calls the
                 Manual agent and the Web agent in parallel, and returns a technical plan.
  Manual agent   semantic RAG over the manual for her exact device model.
  Web agent      reuses a saved guide if one fits; otherwise searches the web (any site) and
                 saves what it found as a new guide.
  Simplifier     turns one technical step into one plain sentence she can follow.
  Critic         rejects a simplified step that is not one action, plain, short and safe.

Escalation is not an agent. It is code in guardrails.py.
"""

import json
from dataclasses import dataclass, field
from typing import Literal

from agents import ModelSettings, Agent, RunContextWrapper, RunHooks, Runner, function_tool
from pydantic import BaseModel, Field

from . import config, guides, manuals, websearch
from .state import Session


@dataclass
class Ctx:
    """RunContext shared by every agent and tool in one request. The models never see it."""

    session: Session
    profile: dict
    web_sources: list[str] = field(default_factory=list)  # trusted pages found in this request
    manual_pages: list[int] = field(default_factory=list)
    guide_used: str = ""
    guide_saved: str = ""

    def log(self, agent: str, event: str, detail="") -> None:
        self.session.log(agent, event, detail)


class LiveHooks(RunHooks[Ctx]):
    """Hooks: every agent start/finish and tool call goes to the session log, so the page can
    show the agents working while she waits."""

    async def on_agent_start(self, context: RunContextWrapper[Ctx], agent: Agent) -> None:
        context.context.log(agent.name, "start")

    async def on_tool_start(self, context: RunContextWrapper[Ctx], agent: Agent, tool) -> None:
        context.context.log(agent.name, "tool", getattr(tool, "name", str(tool)))

    async def on_agent_end(self, context: RunContextWrapper[Ctx], agent: Agent, output) -> None:
        text = output.model_dump() if isinstance(output, BaseModel) else str(output)
        context.context.log(agent.name, "done", text if isinstance(text, dict) else text[:1500])


HOOKS = LiveHooks()


# ---------------------------------------------------------------- Manual agent (RAG)


@function_tool
async def search_manual(ctx: RunContextWrapper[Ctx], device_id: str, query: str) -> str:
    """Search the user's own manual for one device. Returns the closest passages with page numbers.

    Args:
        device_id: the device id, e.g. 'samsung-un55tu7000'.
        query: what to look for, in the words a manual would use, e.g. 'power indicator does not light'.
    """
    family = guides.checked_guides(device_id)
    if family:
        # Her family's hand-checked instructions for this phone are part of its manual.
        ctx.context.log("Manual agent", "family manual", [g["name"] for g in family])
    if not manuals.has_manual(device_id):
        if family:
            return json.dumps([{"page": "family manual: " + g["name"], "text": g["text"]} for g in family])
        return f"There is no manual on file for {device_id}. Report NOT IN MANUAL."
    hits = [{"page": "family manual: " + g["name"], "text": g["text"]} for g in family]
    hits += await manuals.search(device_id, query)
    ctx.context.manual_pages += [h["page"] for h in hits]
    ctx.context.log("Manual agent", "search", {"query": query, "pages": [h["page"] for h in hits]})
    return json.dumps(hits)


manual_agent = Agent(
    name="Manual agent",
    instructions="""\
You look up instructions in the manual for one specific device. The manual is the only source.

1. Call search_manual with the device id and the problem in manual wording. Try up to 3
   different wordings if the first results don't answer it (e.g. 'no power', 'standby light',
   'remote control not working').
2. Report the relevant instructions as numbered technical steps, in the manual's order, each with
   its page number, e.g. "3. Press the power button on the bottom center of the TV (p. 12)".
   Include where the buttons physically are if the manual says.
3. If the manual does not cover it, reply exactly: NOT IN MANUAL.
Never add steps that are not in the passages.""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    tools=[search_manual],
)


# ---------------------------------------------------------------- Web agent (research + documents)


@function_tool
def list_saved_guides(ctx: RunContextWrapper[Ctx], device_id: str) -> str:
    """List guides already written for this device (and general ones). Check here before searching.

    Args:
        device_id: the device id, or 'general' for app questions not tied to one device.
    """
    found = guides.list_guides(device_id)
    ctx.context.log("Web agent", "list_guides", [g["name"] for g in found])
    return json.dumps(found) if found else "No saved guides yet for this device."


@function_tool
def read_saved_guide(ctx: RunContextWrapper[Ctx], name: str) -> str:
    """Read one saved guide.

    Args:
        name: the guide name from list_saved_guides, e.g. 'samsung-un55tu7000/tv-will-not-turn-on.md'.
    """
    text = guides.read_guide(name)
    if text is None:
        return f"No guide called {name!r}."
    ctx.context.guide_used = name
    ctx.context.log("Web agent", "read_guide", name)
    return text


@function_tool
async def search_web(ctx: RunContextWrapper[Ctx], query: str) -> str:
    """Search the web (any site: help pages, forums, how-to sites) for instructions for her exact
    model and system version.

    Args:
        query: include the brand and model, e.g. 'Samsung UN55TU7000 TV will not turn on'.
    """
    r = await websearch.search(query)
    ctx.context.web_sources += r.get("sources", [])
    ctx.context.log("Web agent", "search_web", {"query": query, "found": r["found"], "sources": r.get("sources", [])})
    return json.dumps(r)


@function_tool
def save_guide(ctx: RunContextWrapper[Ctx], device_id: str, topic: str, steps: list[str]) -> str:
    """Save instructions you found online as a guide, so next time there is no need to search.

    Args:
        device_id: the device id, or 'general' if it applies to any device (e.g. a WhatsApp feature).
        topic: a short title, e.g. 'TV will not turn on' or 'Send a photo on WhatsApp'.
        steps: the numbered technical steps, one action each, in order.
    """
    if not ctx.context.web_sources:
        return "Not saved: there is no web source from search_web in this request to back it up."
    name = guides.save_guide("" if device_id == "general" else device_id, topic, steps,
                             list(dict.fromkeys(ctx.context.web_sources)))
    ctx.context.guide_saved = name
    ctx.context.log("Web agent", "save_guide", name)
    return f"Saved as {name}."


web_agent = Agent(
    name="Web agent",
    instructions="""\
You find instructions online and write them down so they can be reused.

1. list_saved_guides for the device. Guides titled "CHECKED BY FAMILY" were written and tested by
   hand on her real phone: if one matches the question, read it and report its steps EXACTLY as
   written, in the same order, and say they are checked by family. Do not search.
   If another saved guide clearly matches, read_saved_guide and report its steps. Do not search.
2. Otherwise search_web once or twice, always with the brand, model AND system version in the
   query (e.g. 'Samsung Galaxy J2 Android 7 turn off do not disturb'). Steps for a different
   version are not good enough: say which version the steps are for.
3. If you found instructions for her model and version, save_guide with a short topic and the steps (one action
   each), then report the steps and the source domains.
4. If nothing for her model was found, reply exactly: NOT FOUND ONLINE.
Never invent steps.""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    tools=[list_saved_guides, read_saved_guide, search_web, save_guide],
)


# ---------------------------------------------------------------- Orchestrator (router)


async def _run_sub(ctx: RunContextWrapper[Ctx], agent: Agent, prompt: str) -> str:
    """Agent-as-tool: run a sub-agent in a fresh context; only its report comes back."""
    result = await Runner.run(agent, prompt, context=ctx.context, hooks=HOOKS, max_turns=8)
    return str(result.final_output)


@function_tool
async def ask_manual_agent(ctx: RunContextWrapper[Ctx], device_id: str, question: str) -> str:
    """Ask the Manual agent to find instructions in this device's manual. Call it in the same turn
    as ask_web_agent so they run in parallel.

    Args:
        device_id: one of her device ids.
        question: the problem in plain words, e.g. 'TV does not turn on'.
    """
    return await _run_sub(ctx, manual_agent, f"Device id: {device_id}\nProblem: {question}")


@function_tool
async def ask_web_agent(ctx: RunContextWrapper[Ctx], device_id: str, device_description: str, question: str) -> str:
    """Ask the Web agent to find (or reuse) instructions online. Call it in the same turn
    as ask_manual_agent so they run in parallel.

    Args:
        device_id: one of her device ids, or 'general' if no device fits.
        device_description: brand and model, e.g. 'Samsung UN55TU7000 TV' or 'iPhone 12 with WhatsApp'.
        question: the problem in plain words.
    """
    return await _run_sub(ctx, web_agent,
                          f"Device id: {device_id}\nDevice: {device_description}\nQuestion: {question}")


@function_tool
def remember_device(ctx: RunContextWrapper[Ctx], name: str, kind: str, brand: str, model: str = "",
                    os: str = "") -> str:
    """Save a device she mentioned that is not in her list yet, or fill in the operating system of
    one that has none, so Techie knows it next time. Only call this when the brand is known
    (e.g. 'my Samsung TV', 'my iPhone 12').

    Args:
        name: what she calls it, e.g. 'your TV' or 'your phone'.
        kind: tv, phone, tablet, computer, router, remote, or other.
        brand: e.g. 'Samsung', 'Apple'.
        model: the model if she said it, e.g. 'iPhone 12'. Empty if unknown.
        os: the operating system and version it most likely runs, with the maker's skin, e.g.
            'Android 7.1 (Samsung TouchWiz)', 'iOS 17', 'Tizen (Samsung Smart TV, 2020)'.
    """
    from . import memory

    device = memory.add_device(ctx.context.session.user, name, kind, brand, model or kind, os)
    ctx.context.profile["devices"] = [d for d in ctx.context.profile["devices"] if d["id"] != device["id"]] + [device]
    ctx.context.log("Orchestrator", "remember_device", device)
    return f"Saved. Its device id is {device['id']}."


class PlanStep(BaseModel):
    action: str = Field(description="ONE physical action, e.g. 'Unplug the TV power cord from the wall'")
    check_fixed: bool = Field(description="true if after this action she should check whether the problem is "
                                          "fixed; false if it is a preparation step for the next one")
    expect_to_see: str = Field(description="what she should see or notice right after doing it, e.g. 'the Gallery "
                                           "app opens and shows small squares of her photos'")
    test: str = Field(default="", description="for check_fixed steps: how she can test it, as a plain question, "
                                              "e.g. 'Ask someone to call you. Is the ringing louder now?'")


class Fix(BaseModel):
    name: str = Field(description="the fix in a few words, e.g. 'turn the volume up', 'check Do not disturb'. "
                                  "ONE fix per entry: sound mode, Do not disturb and the ringtone slider are "
                                  "three separate fixes, even if they are in the same menu.")
    how_likely: int = Field(description="1-10: how likely this fixes it AND how obvious it is to try first. "
                                        "Silent phone: volume button 10, silent/vibrate and Do not disturb 9, "
                                        "ringtone slider in Settings 6, accessibility 3, restart 3. TV won't turn "
                                        "on: plugged in 10, remote power 9, power button on the TV 8, remote "
                                        "batteries 8, unplug for 60 seconds 6.")
    steps: list[PlanStep] = Field(description="the single actions for this fix, in order. The last one is "
                                              "where she tests whether it worked.")


class Plan(BaseModel):
    device_id: str = Field(description="the id of her device this is about, or 'general'")
    device_name: str = Field(description="'your phone', 'your TV', 'your tablet'... never the brand or model")
    kind: Literal["broken", "howto"] = Field(description="'broken' if something is not working, 'howto' if she wants to do something")
    problem: str = Field(description="the problem in a few words")
    fixes: list[Fix] = Field(description="for 'broken': each separate fix to try (the system sorts them by "
                                         "how_likely). For 'howto': ONE fix holding all the steps in order.")
    sources: list[str] = Field(description="where the steps came from, e.g. 'manual p.12', 'samsung.com', 'saved guide'")
    needs_person_now: bool = Field(description="true only if what she said sounds dangerous or clearly needs a repair")
    reason: str = Field(default="", description="why a person is needed now, if so")


def orchestrator_instructions(ctx: RunContextWrapper[Ctx], agent: Agent) -> str:
    p = ctx.context.profile
    devices = "\n".join(f"- id={d['id']}: {d['name']} ({d['kind']}, {d['brand']} {d['model']}, "
                        f"system: {d.get('os') or 'NOT KNOWN'})" for d in p["devices"]) or "- none registered"
    recent = "\n".join(f"- {h.get('problem')}: {h.get('outcome')}" for h in p["history"][-5:]) or "- none"
    checked = "\n\n".join(f"### {g['name']}\n{g['text']}" for d in p["devices"] for g in guides.checked_guides(d["id"]))
    checked_block = (f"""

GUIDES CHECKED BY FAMILY (tested by hand on her real phone). If one matches the question, it wins
over the manual and the web: build the plan from its steps exactly, in its order, with its words,
and do not add other fixes before or between them.
You must STILL do step 3 first: call ask_manual_agent and ask_web_agent together, every time. Leave out its steps for checking the screen,
waking or unlocking the phone, and finding an app on the home screen: the system does those itself.

{checked}""" if checked else "")
    return f"""\
You coordinate a team that helps an older woman with her phone, TV and other devices.

Her devices:
{devices}

Her recent problems:
{recent}{checked_block}

1. Decide which of her devices the question is about ("the TV" is her TV; WhatsApp runs on her
   phone). If she names a device by brand that is not in her list (e.g. "my LG TV", "My device:
   Samsung J2"), call remember_device first and use the id it returns. If no device fits, use
   device_id 'general'.
   If the device's system is NOT KNOWN, call remember_device for it (same name, kind, brand,
   model) with the operating system and version that model most likely runs, e.g. Samsung Galaxy
   J2 -> 'Android 7.1 (Samsung TouchWiz)'.
2. Decide the kind: 'broken' if something is not working, 'howto' if she wants to do something.
3. In ONE turn, call ask_manual_agent and ask_web_agent together so they run in parallel.
   (Skip ask_manual_agent for 'general'.) Always give the web agent the exact brand, model AND
   system version, e.g. 'Samsung Galaxy J2, Android 7.1 (TouchWiz)'.
4. Merge their reports into one plan of technical steps for HER model and system version. Menus,
   buttons and the pull-down panel are different on every version: only use buttons and menus that
   exist on hers, and when you are not sure a shortcut exists there (e.g. a "Do not disturb" button
   in the pull-down panel on older Android), use the Settings route for her version instead.
   Prefer the manual. BUT if the web agent reports a guide CHECKED BY FAMILY, it wins over
   everything: use its steps exactly, in its order, with its words. Leave out its steps for
   checking the screen, waking or unlocking the phone and finding an app on the home screen: the
   system does those itself.
   For 'broken', order the fixes from MOST obvious and likely to least, the way a helpful
   grandchild would try them, and put a test after each fix. Examples:
   - phone doesn't ring: turn the volume up with the side button -> check silent / vibrate mode
     and Do Not Disturb -> ringtone volume in Settings -> restart the phone.
   - TV won't turn on: is it plugged in -> power button on the remote -> power button on the TV
     itself -> new batteries in the remote -> unplug for 60 seconds and plug back in.
   - phone won't charge: charger pushed in at both ends -> a different wall socket -> clean the
     charging hole -> restart.
   In general: physical buttons and switches she can reach (volume, power, a ring switch) ->
   the quick pull-down panel -> Settings menus -> restarting. Include every common fix (e.g. the
   remote's batteries for a TV) before rare ones (Bluetooth, unknown callers, accessibility).
   Never start with an unlikely cause (headphones plugged in, accessibility settings, restarting).
   Put each fix in its own entry in fixes, with how_likely, so the most obvious one is tried
   first. For 'howto', put all the steps in order in ONE fix.
5. Write steps at the level you would give a normal adult: "Open the Gallery app", "Touch the
   photo you want to send", "Touch Share". Do NOT spell out how to find things yet: if she gets
   stuck, the system breaks that one step down further for her. 3 to 8 steps is typical.
6. Name apps by the label written under their picture on HER model (Samsung phones: "Gallery";
   Google Pixel and iPhone: "Photos"). Only mention a colour or shape if a source says it.
7. Each step is one thing she DOES (no steps that are only looking at something). Split sequences: "unplug, wait 60 seconds, plug back in" is three
   steps. No "if ..." steps. When there are two similar buttons, say which one ("the top half of
   the volume button, which makes it louder").
8. For every step, fill expect_to_see: what she will see or notice right after doing it.
   Set check_fixed=true on a step after which the problem might be solved, and give a test she can
   do herself ("Ask someone to call you. Is the ringing louder now?", "Is there a picture on the
   TV now?"). Preparation steps have check_fixed=false. For 'howto' plans all are false.
9. Include steps like opening the device, a factory reset or contacting a repair service only as the
   last step if the sources say so; the system will stop before them and call family.
10. Set needs_person_now if she describes smoke, burning smells, sparks, water damage or a broken screen.
11. device_name is always "your phone", "your TV", "your tablet" or "your computer": never a brand."""


orchestrator = Agent(
    name="Orchestrator",
    instructions=orchestrator_instructions,
    # Its first move is always a tool call (the SDK resets this to "auto" after a tool runs), so
    # it can't skip the Manual and Web agents even when a checked guide is in its instructions.
    model=config.MODEL, model_settings=config.SETTINGS.resolve(ModelSettings(tool_choice="required")),
    tools=[remember_device, ask_manual_agent, ask_web_agent],
    output_type=Plan,
)


# ---------------------------------------------------------------- Simplifier + Critic


class Simple(BaseModel):
    message: str = Field(description="what to say to her: one action, warm, plain, under 30 words")


class Critique(BaseModel):
    ok: bool
    problems: list[str] = Field(default_factory=list, description="what to fix, if not ok")


def simplifier_instructions(ctx: RunContextWrapper[Ctx], agent: Agent) -> str:
    """Dynamic instructions: brief at level 0, more and more hand-holding as steps get broken down."""
    s = ctx.context.session
    depth = s.depths[s.cursor] if s.cursor < len(s.depths) else 0
    notes = "\n".join(f"- {n}" for n in ctx.context.profile["notes"]) or "- nothing noted yet"
    if depth == 0:
        level = """\
Level: BRIEF. Say it the way you would to a friend, in one short sentence, with a few words on what
it is for: "Open your Gallery, where your photos are." Don't explain how to find it yet: if she
doesn't know how, the system breaks it down for her next."""
    else:
        level = f"""\
Level: DETAILED (she was stuck {depth} time{'s' if depth > 1 else ''}, so she needs exact help).
- Describe exactly where it is and what it looks like, using the technical step.
- Use everyday words only. Not: adapter (say "the plug of your charger"), outlet (say "the socket in
  the wall"), home screen (say "the screen with all the little pictures"), icon, menu, swipe (say
  "slide your finger"), tap (say "touch").
- If there are two similar buttons, say exactly which one."""
    return f"""\
You explain ONE step to an older woman who is not comfortable with technology.

{level}

Always:
- Exactly one thing to do. Never "and then". Under 30 words. "You", no pet names.
- Plain and direct, like a helpful neighbour. No filler or reassurance: never "take a breath",
  "gently", "slowly", "together", "don't worry", "take your time". Just say what to do and where.
- Words she should look for on the screen go in quotes: the word "Share".
- Only mention a colour or shape if the technical step says it. Otherwise name it by the word
  written under it ("the picture with the word "Gallery" under it").
- Never say the brand or model. Say "your phone" or "your TV".
- Don't promise a button is there unless she mentioned it or the technical step says it is on
  her screen. If unsure, ask her to look for the words: Look for the words "Do not disturb".
- Do NOT ask a question at the end. The system asks her what she sees.

What we know about her:
{notes}"""


simplifier = Agent(
    name="Simplifier",
    instructions=simplifier_instructions,
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    output_type=Simple,
)

critic = Agent(
    name="Critic",
    instructions="""\
You check one instruction written for an older woman who is not comfortable with technology.
You are told its level.

Always required:
- exactly one thing to do;
- no brand or model names; words she must find on the screen are in quotes;
- no colours or shapes that are not in the technical step;
- it matches the technical step (nothing added, nothing important left out);
- safe: no opening devices, tools, wiring, or erasing anything (plugging or unplugging a power
  cord and changing remote batteries are safe).
BRIEF level: short and friendly is the goal. "Open your Gallery, where your photos are" is fine;
do NOT ask for more detail.
DETAILED level: she must know exactly where to look and what to touch, every word is an everyday
word (no adapter, outlet, home screen, icon, menu, swipe, tap), and with two similar buttons it
says which one.
Otherwise ok=false and list each problem in a few words.""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    output_type=Critique,
)


# ---------------------------------------------------------------- Breakdown (when she is stuck)


class SubStep(BaseModel):
    action: str = Field(description="ONE small physical action")
    expect_to_see: str = Field(description="what she will see right after it")


class Breakdown(BaseModel):
    steps: list[SubStep] = Field(description="1 to 4 smaller actions that lead up to the step she was stuck on")


breakdown_agent = Agent(
    name="Breakdown",
    instructions="""\
An older woman could not do one step. Give 1 to 4 smaller actions that lead up to it, starting
from where she is now, for her exact device model.

- Use what she said and any hint she gave ("you need to tell me to flip through the pages").
- When she asks where something is or can't find it on a phone, ALWAYS start from step 1 below,
  even if she might already be there. Guide the search in the order a person would look:
  1. get to the screen with all the little pictures (her model's Home button, or slide up from
     the bottom on newer phones);
  2. look on that page for the word under the picture (e.g. "Gallery");
  3. slide a finger from right to left across the screen to see the next page, and look again;
  4. open the list of all of them (on many Samsung phones, the picture with the word "Apps").
  Each of these is its own action.
- Name things by the words on the screen. Only mention colours or shapes you are sure of for her model.
- Use her exact system version: menus differ between versions. If something she looked for is not
  there, go another way (usually the "Settings" route for her version), don't send her back to it.
- Give only the actions that get her to the point where she can do the final action. Do NOT
  include the final action itself (e.g. "Touch Gallery"): the system adds it at the end.
- No "if ..." actions. Nothing unsafe (no opening the device, no resets, no passwords).""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    output_type=Breakdown,
)


# ---------------------------------------------------------------- Listener (what she sees)


class Reading(BaseModel):
    described_screen: bool = Field(description="true only if she actually described what is on her screen or "
                                               "device. false for 'I don't see it', 'yes', 'no', questions, hints")
    screen: str = Field(default="", description="if she described it: where she most likely is, e.g. 'the "
                                                "Google Photos app'")
    confirm: str = Field(default="", description="only if she described it: one short everyday sentence, e.g. "
                                                 "\"It sounds like you are looking at your photos in Gallery.\"")
    intent: Literal["on_track", "fixed", "not_fixed", "stuck", "different_place", "lost", "new_problem", "chat"] = Field(
        description="on_track: what she sees matches what she should see after the step. "
                    "fixed: the problem is solved. not_fixed: she did the step but the problem is still there. "
                    "stuck: she could not find or do the step, doesn't know what something is, or tells you "
                    "how you should have explained it (a hint). "
                    "different_place: she is somewhere that also works for the goal; give new_steps from there. "
                    "lost: she is somewhere that does not help; give a detour_step. "
                    "new_problem: a different goal. chat: a plain question you can answer in a sentence.")
    hint: str = Field(default="", description="if she told you how to help her, e.g. 'tell me to flip through pages'")
    next_step: int = Field(default=0, description="for on_track: the number (from 'Steps from here') of the step "
                                                  "she should do next. Usually 2. Higher if what she sees shows she "
                                                  "is already past some steps (e.g. she already sees the word "
                                                  "'Gallery', so skip the searching steps).")
    new_steps: list[str] = Field(default_factory=list, description="for different_place: the remaining steps "
                                                                   "from where she is now to the goal")
    detour_step: str = Field(default="", description="for lost: ONE action that gets her back")
    reply: str = Field(default="", description="for chat: a short, warm answer in everyday words, under 30 words")


listener = Agent(
    name="Listener",
    instructions="""\
After every step, an older woman tells you what she sees (or that she is stuck). Decide what it
means. You get: her device model, the goal, the step she was given, what she should see after it,
the last screen she described, and what she typed.

- Only say where she is (described_screen, screen, confirm) if she actually described her screen.
  "I don't see it" is NOT a description: do not guess where she is.
- Use her exact model to tell similar screens apart (on Samsung phones "Gallery" holds albums of
  photos; "Google Photos" is a different app that also has her photos).
- "I don't see it", "where is that?", "what is Gallery?", or advice on how you should explain
  ("you need to tell me to scroll") -> stuck. Put any advice in hint.
- Matches what she should see -> on_track (or fixed / not_fixed for a test step).
- Never assume a button is on her screen. If the step needs a button or word she did not mention
  (e.g. she lists "the time, donotreply, missed call" and the step is "touch Do not disturb"), it
  is probably not there on her version: that is stuck, not on_track.
- If she is already further along than the current step, that is on_track: set next_step to the
  first step in 'Steps from here' that she still needs to do.
- Seeing a word like "Gallery" under a picture means she is on the screen with all the little
  pictures, NOT inside Gallery.
- Somewhere that also reaches the goal -> different_place, and new_steps must go all the way to
  the goal (for sending a photo: up to pressing send). Somewhere that doesn't -> lost.
- "yes", "done" -> on_track. "no", "still black" on a test step -> not_fixed.
- confirm and reply use everyday words: never home screen, app, icon, menu, swipe or tap.""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    output_type=Reading,
)
