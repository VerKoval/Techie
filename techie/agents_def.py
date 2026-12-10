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


class Plan(BaseModel):
    device_id: str = Field(description="the id of her device this is about, or 'general'")
    device_name: str = Field(description="what she calls it, e.g. 'your TV'")
    kind: Literal["broken", "howto"] = Field(description="'broken' if something is not working, 'howto' if she wants to do something")
    problem: str = Field(description="the problem in a few words")
    steps: list[PlanStep] = Field(description="single actions, simplest and safest first, at most 10")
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
   phone). If she names a device by brand that is not in her list (e.g. "my LG TV"), call
   remember_device first and use the id it returns. If no device fits, use device_id 'general'.
2. Decide the kind: 'broken' if something is not working, 'howto' if she wants to do something.
3. In ONE turn, call ask_manual_agent and ask_web_agent together so they run in parallel.
   (Skip ask_manual_agent for 'general'.)
4. Merge their reports into one plan of technical steps. Prefer the manual for her exact model.
   For 'broken', start with the simplest checks: is it plugged in, the power button on the device
   itself, the remote's batteries, unplug for 60 seconds and plug back in. Then the specific fixes.
   For 'howto', list the steps in order.
5. Every step is exactly ONE physical action she does. Split sequences: "unplug, wait 60 seconds,
   plug back in" is three steps. No "if ..." steps and no steps that are only looking at something.
   Set check_fixed=true on the step after which the problem might be solved (e.g. "Plug the cord
   back in" or "Press the power button on the TV"), false on preparation steps (e.g. "Unplug the
   cord"). For 'howto' plans, set check_fixed=false on all steps except the last.
6. Include steps like opening the device, a factory reset or contacting a repair service only as the
   last step if the sources say so; the system will stop before them and call family.
7. Set needs_person_now if she describes smoke, burning smells, sparks, water damage or a broken screen."""


orchestrator = Agent(
    name="Orchestrator",
    instructions=orchestrator_instructions,
    model=config.MODEL, model_settings=config.SETTINGS,
    tools=[remember_device, ask_manual_agent, ask_web_agent],
    output_type=Plan,
)


# ---------------------------------------------------------------- Simplifier + Critic


class Simple(BaseModel):
    message: str = Field(description="what to say to her: one action, warm, plain, under 25 words")


class Critique(BaseModel):
    ok: bool
    problems: list[str] = Field(default_factory=list, description="what to fix, if not ok")


def simplifier_instructions(ctx: RunContextWrapper[Ctx], agent: Agent) -> str:
    notes = "\n".join(f"- {n}" for n in ctx.context.profile["notes"]) or "- nothing noted yet"
    return f"""\
You explain ONE technical step to an older woman who is not comfortable with technology.

Rules:
- Exactly one action. Never "and then".
- Under 25 words. Warm and calm. Talk to her as "you". No pet names like "dear".
- Describe what she can see and touch: where the button is, its shape, colour, or the picture on it.
  ("the small round button on the right edge of the phone", "the green square with a white phone").
- No technical words: no settings menu, toggle, icon, swipe, reboot, Wi-Fi, HDMI, input, navigate.
- If this is a retry, explain it a different way, with more help finding the button.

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
You check one instruction written for an older woman who is not comfortable with technology.
Approve it (ok=true) only if ALL are true:
- it asks for exactly one action;
- a person who has never used a smartphone menu would know what to touch or press;
- it says where the thing is or what it looks like;
- it has no technical words;
- it matches the technical step (nothing added, nothing important left out);
- it is safe: no opening devices, tools, wiring, or erasing anything. (Plugging or unplugging a
  power cord, and changing remote batteries, are safe.)
Otherwise ok=false and list each problem in a few words.""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    output_type=Critique,
)


# ---------------------------------------------------------------- Listener (her free-typed replies)


class Reading(BaseModel):
    intent: Literal["yes", "no", "lost", "new_problem", "chat"] = Field(
        description="yes: she did the step / it works now. no: it didn't work or she couldn't do it, nothing more. "
                    "lost: she describes being somewhere unexpected or seeing something that doesn't match the step. "
                    "new_problem: she is asking about something different. chat: a question or remark about the step.")
    where_she_is: str = Field(default="", description="for 'lost': what she seems to be looking at, e.g. 'the Photos app'")
    detour_step: str = Field(default="", description="for 'lost': ONE technical action that gets her back to where "
                                                     "the current step starts, e.g. 'Go back to the home screen'")
    reply: str = Field(default="", description="for 'chat': a short, warm, plain answer, under 30 words")


listener = Agent(
    name="Listener",
    instructions="""\
You read what an older woman typed while Techie is walking her through a problem one step at a
time, and decide what it means. You will get her device, the goal, the step she was just given,
and what she typed.

- "yes", "done", "ok it's on", "I did it" -> yes.
- "no", "nothing happened", "still off" -> no.
- If she describes what she sees and it shows she is in the wrong place (a different app, a menu,
  a screen full of pictures when she should be in a chat), that is lost. Say where she probably is,
  and give ONE detour step that gets her back to where the current step starts (usually back to
  the home screen, or back to the right app).
- A different device or goal -> new_problem.
- A question about the step ("what does it look like?", "which button?") -> chat, with a reply.""",
    model=config.FAST_MODEL, model_settings=config.SETTINGS,
    output_type=Reading,
)
