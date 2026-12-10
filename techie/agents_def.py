"""The five agents.

  Orchestrator   routes the question to one of her devices and a question type, calls the
                 Manual agent and the Web agent in parallel, and returns a technical plan.
  Manual agent   semantic RAG over the manual for her exact device model.
  Web agent      reuses a saved guide if one fits; otherwise searches official support sites and
                 saves what it found as a new guide.
  Simplifier     turns one technical step into one plain sentence she can follow.
  Critic         rejects a simplified step that is not one action, plain, short and safe.

Escalation is not an agent. It is code in guardrails.py.
"""

import json
from dataclasses import dataclass, field
from typing import Literal

from agents import Agent, RunContextWrapper, RunHooks, Runner, function_tool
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
    if not manuals.has_manual(device_id):
        return f"There is no manual on file for {device_id}. Report NOT IN MANUAL."
    hits = await manuals.search(device_id, query)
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
    """Search official support websites (manufacturers, app makers) for instructions.
    Results from forums or blogs are thrown away.

    Args:
        query: include the brand and model, e.g. 'Samsung UN55TU7000 TV will not turn on'.
    """
    r = await websearch.search(query)
    ctx.context.web_sources += r.get("sources", [])
    ctx.context.log("Web agent", "search_web", {"query": query, "found": r["found"], "sources": r.get("sources", []),
                                                "rejected": r.get("rejected_domains", [])})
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
        return "Not saved: there is no official source from search_web in this request to back it up."
    name = guides.save_guide("" if device_id == "general" else device_id, topic, steps,
                             list(dict.fromkeys(ctx.context.web_sources)))
    ctx.context.guide_saved = name
    ctx.context.log("Web agent", "save_guide", name)
    return f"Saved as {name}."


web_agent = Agent(
    name="Web agent",
    instructions="""\
You find instructions online and write them down so they can be reused.

1. list_saved_guides for the device. If a guide clearly matches the question, read_saved_guide and
   report its steps. Do not search.
2. Otherwise search_web once or twice, always with the brand and model in the query.
3. If you found official instructions, save_guide with a short topic and the steps (one action
   each), then report the steps and the source domains.
4. If nothing official was found, reply exactly: NOT FOUND ONLINE.
Never invent steps, and never use steps from a source search_web rejected.""",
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
    """Ask the Web agent to find (or reuse) official instructions online. Call it in the same turn
    as ask_manual_agent so they run in parallel.

    Args:
        device_id: one of her device ids, or 'general' if no device fits.
        device_description: brand and model, e.g. 'Samsung UN55TU7000 TV' or 'iPhone 12 with WhatsApp'.
        question: the problem in plain words.
    """
    return await _run_sub(ctx, web_agent,
                          f"Device id: {device_id}\nDevice: {device_description}\nQuestion: {question}")


@function_tool
def remember_device(ctx: RunContextWrapper[Ctx], name: str, kind: str, brand: str, model: str = "") -> str:
    """Save a device she mentioned that is not in her list yet, so Techie knows it next time.
    Only call this when she names at least the brand (e.g. 'my Samsung TV', 'my iPhone 12').

    Args:
        name: what she calls it, e.g. 'your TV' or 'your phone'.
        kind: tv, phone, tablet, computer, router, remote, or other.
        brand: e.g. 'Samsung', 'Apple'.
        model: the model if she said it, e.g. 'iPhone 12'. Empty if unknown.
    """
    from . import memory

    device = memory.add_device(ctx.context.session.user, name, kind, brand, model or kind)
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


class Plan(BaseModel):
    device_id: str = Field(description="the id of her device this is about, or 'general'")
    device_name: str = Field(description="'your phone', 'your TV', 'your tablet'... never the brand or model")
    kind: Literal["broken", "howto"] = Field(description="'broken' if something is not working, 'howto' if she wants to do something")
    problem: str = Field(description="the problem in a few words")
    steps: list[PlanStep] = Field(description="single actions, simplest and safest first, at most 12")
    sources: list[str] = Field(description="where the steps came from, e.g. 'manual p.12', 'samsung.com', 'saved guide'")
    needs_person_now: bool = Field(description="true only if what she said sounds dangerous or clearly needs a repair")
    reason: str = Field(default="", description="why a person is needed now, if so")


def orchestrator_instructions(ctx: RunContextWrapper[Ctx], agent: Agent) -> str:
    p = ctx.context.profile
    devices = "\n".join(f"- id={d['id']}: {d['name']} ({d['kind']}, {d['brand']} {d['model']})"
                        for d in p["devices"]) or "- none registered"
    recent = "\n".join(f"- {h.get('problem')}: {h.get('outcome')}" for h in p["history"][-5:]) or "- none"
    return f"""\
You coordinate a team that helps an older woman with her phone, TV and other devices.

Her devices:
{devices}

Her recent problems:
{recent}

1. Decide which of her devices the question is about ("the TV" is her TV; WhatsApp runs on her
   phone). If she names a device by brand that is not in her list (e.g. "my LG TV", "My device:
   Samsung J2"), call remember_device first and use the id it returns. If no device fits, use
   device_id 'general'.
2. Decide the kind: 'broken' if something is not working, 'howto' if she wants to do something.
3. In ONE turn, call ask_manual_agent and ask_web_agent together so they run in parallel.
   (Skip ask_manual_agent for 'general'.) Always give the web agent the exact brand and model.
4. Merge their reports into one plan of technical steps for HER model. Prefer the manual.
   For 'broken', start with the simplest checks: is it plugged in, the power button on the device
   itself, the remote's batteries, unplug for 60 seconds and plug back in. Then the specific fixes.
   For 'howto', list the steps in order.
5. She does not know what the "home screen" is. For any phone or tablet task, the FIRST step is
   getting to the home screen the way HER model does it (e.g. Samsung Galaxy J2: press the
   rectangular Home button below the screen; iPhone 8 or older: press the round button below the
   screen; newer iPhones and most new Androids: slide a finger up from the very bottom edge).
6. Name apps by the label written under their picture on HER model (Samsung phones: "Gallery";
   Google Pixel: "Photos"; iPhone: "Photos"). Describe the picture too ("the flower picture
   called Gallery").
7. Every step is exactly ONE physical action. Split sequences: "unplug, wait 60 seconds, plug back
   in" is three steps. No "if ..." steps. When there are two similar buttons, say which one
   ("the top half of the volume button, which makes it louder").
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
    model=config.MODEL, model_settings=config.SETTINGS,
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
    notes = "\n".join(f"- {n}" for n in ctx.context.profile["notes"]) or "- nothing noted yet"
    return f"""\
You explain ONE technical step to an older woman who is not comfortable with technology.

Rules:
- Exactly one action. Never "and then". Under 30 words. Warm and calm. Talk to her as "you".
  No pet names like "dear".
- Use everyday words only. Not: adapter (say "the plug of your charger"), wall outlet (say "the
  socket in the wall"), home screen or main screen (say "the screen with all the little pictures"),
  app (say "the picture called ..."), icon, menu, toggle, swipe (say "slide your finger"), tap
  (say "touch"), settings menu, Wi-Fi, HDMI, input, navigate, reboot.
- Describe what she can see and touch: where it is, its shape, colour, or the picture on it.
- Any word she should look for on the screen goes in quotes, with what it is next to:
  touch the word "Share" at the bottom left. Name pictures by the word under them:
  the flower picture called "Gallery".
- If there are two similar buttons, say exactly which one ("the top half of the long button on
  the left side, the part closer to the top of the phone").
- Never say the brand or model. Say "your phone" or "your TV".
- Do NOT ask a question at the end. The system asks her what she sees.
- If this is a retry, explain it a different way, with more help finding it.

What we know confuses her:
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
You check one instruction written for an older woman who has never used a smartphone menu.
Approve it (ok=true) only if ALL are true:
- it asks for exactly one action;
- she would know exactly what to touch or press, and where it is;
- every word is an everyday word (no adapter, outlet, home screen, app, icon, menu, swipe, tap);
- words she must find on the screen are in quotes;
- if there are two similar buttons, it says which one;
- it does not use a brand or model name;
- it matches the technical step (nothing added, nothing important left out);
- it is safe: no opening devices, tools, wiring, or erasing anything. (Plugging or unplugging a
  power cord, and changing remote batteries, are safe.)
Otherwise ok=false and list each problem in a few words.""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    output_type=Critique,
)


# ---------------------------------------------------------------- Listener (what she sees)


class Reading(BaseModel):
    screen: str = Field(default="", description="where she most likely is, e.g. 'the Google Photos app', 'the "
                                                "home screen', 'the TV is still black'")
    confirm: str = Field(default="", description="one short plain sentence telling her where she is, e.g. "
                                                 "\"It sounds like you are in Google Photos, where your pictures are.\" "
                                                 "Empty if not needed.")
    intent: Literal["on_track", "fixed", "not_fixed", "stuck", "different_place", "lost", "new_problem", "chat"] = Field(
        description="on_track: what she sees matches what she should see after the step. "
                    "fixed: the problem is solved. not_fixed: she did the step but the problem is still there. "
                    "stuck: she could not find or do the step. "
                    "different_place: she is somewhere that also works for the goal, but different from the plan "
                    "(e.g. Google Photos instead of Gallery); give new_steps from there. "
                    "lost: she is somewhere that does not help; give a detour_step. "
                    "new_problem: she is asking about something different. chat: a question about the step.")
    new_steps: list[str] = Field(default_factory=list, description="for different_place: the remaining technical "
                                                                   "steps from where she is now to the goal, one action each")
    detour_step: str = Field(default="", description="for lost: ONE technical action that gets her back to where "
                                                     "the current step starts")
    reply: str = Field(default="", description="for chat: a short, warm, plain answer, under 30 words")


listener = Agent(
    name="Listener",
    instructions="""\
After every step, an older woman describes what she sees. Work out which screen she is most likely
on, tell her in one plain sentence, and decide what happens next.

You get: her device (brand and model), the goal, the step she was given, what she should see after
it, and what she typed.

- Use her exact model to tell similar screens apart. On Samsung phones, "Gallery" (photos grouped
  in albums, a flower picture) and "Google Photos" (a colourful pinwheel picture) both hold photos;
  YouTube shows videos with red play buttons; the home screen shows many small pictures with words
  under them.
- If what she sees matches what she should see -> on_track (or fixed / not_fixed for a test step).
- If she is somewhere that also gets her to the goal -> different_place, with new_steps from there.
- If she is somewhere that doesn't help -> lost, with ONE detour step back.
- "I can't find it", "there is no ..." -> stuck.
- Short answers count: "yes", "done" -> on_track; "no", "still black" on a test step -> not_fixed.
- A question about the step -> chat, with a reply. A different goal -> new_problem.
Write confirm in everyday words: "It sounds like you are looking at your photos in Gallery." Never
use home screen, app, icon or menu in it (say "the screen with all the little pictures").
Skip it if she only said yes or no.""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    output_type=Reading,
)
