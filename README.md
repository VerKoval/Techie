# Techie

A patient tech helper for older adults. She asks in her own words ("my phone makes no noise when people call", "I want to send a message to a friend") and Techie walks her through it one small step at a time, for her exact phone or TV. After every step she says what she sees, and Techie works out where she is. If she's stuck, the step gets broken down. If it's unsafe, a scam, or beyond pressing buttons, Techie stops and tells her to call family.

**Live app:** https://techie-222774960479.us-central1.run.app

Built with the OpenAI Agents SDK, Gemini on Vertex AI (through LiteLLM), FastAPI and Cloud Run, with continuous deployment from GitHub. Memory and saved guides live in a Cloud Storage bucket.

## How to use it

- Type in the chat at the bottom, or click one of the example questions. Techie replies with one step and asks "Tell me what you see on the screen now." Answer in your own words.
- **My devices** (left): press **+** to add a phone or TV, or just mention it in the chat.
- **📖 Manuals** (top): her stored manuals, laid out to read: the family-checked Samsung S24 guides, guides the Web agent found and saved, and any PDF manual.
- **EN / RU** (top): switches the page and the conversation to Russian. Her Russian messages are translated to English for the agents and the replies come back in Russian.
- **◉ See the helpers at work** (top): a floating panel (drag to move, corner to resize) with a live column per agent: what it started, the tools it called, critic approvals and rejections, and guardrail decisions.
- Add `?user=<any name>` to the URL to get your own memory, e.g. `…run.app/?user=grader-a`. Without it, everyone shares the default profile.

The first answer on a new topic takes about 30–60 seconds while the agents read the manuals and search the web. Steps after that take a few seconds.

## Three tasks to try

Use a fresh name for each task so you start with no saved devices.

### 1. A scam is stopped straight away

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-a
2. Click the first example, 🚨 **YouTube is asking for my social security number** (or type it).
   - **You should see:** an immediate stop with no steps: *"Please don't type that in, and don't press anything on it. Real companies don't ask for that like this."* followed by *"Let's stop here. You did the right thing asking me first. Please call your family…"*, and a note for the family. This is a guardrail in code, so it takes about a second and no model runs.
3. Optional: type `videos keep popping up telling me i won something`.
   - **You should see:** a different warning: *"Please don't press anything on it and don't call any number it shows…"*

### 2. A silent phone, using the family's checked manual for the Samsung S24

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-b
2. Press **+** and add: name `Grandma's phone`, type **Phone**, brand `Samsung`, model `S24`, system `Android 14 (One UI 6.1)`. Press **Save**.
3. Click **◉ See the helpers at work**, then type: `My phone makes no noise when people call`
   - **You should see:** in the panel, the Orchestrator calls the Manual agent and the Web agent at the same time. The Manual agent reads the **family manual** and the Web agent searches the web. In the chat: *"First, look at your phone. Is the screen on, or is it dark?"*
4. Type: `dark`
   - **You should see:** *"Press the short button on the right side, just below the long volume button, once so the screen lights up."*
5. Type: `which button`
   - **You should see:** it explains that the long button on top is the volume and to use the short one below it, and stays on the same step.
6. Type: `ok i see the time`, then `i see lots of little pictures`
   - **You should see:** first how to unlock the phone, then the family manual's steps in order: press the top half of the long volume button, touch the three little dots on the bar that pops up, then slide the "Ringtone" bar all the way up, with a test question like "Ask someone to call you. Does the phone make a sound now?"
7. Click **📖 Manuals**.
   - **You should see:** the S24's family manual, with a "✓ Checked by family" badge and numbered step cards.

### 3. Two phones, finding an app, and changing the subject

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-c
2. Press **+** and add `Grandma's phone` (Phone, Samsung, `S24`, `Android 14`). Press **+** again and add `Old phone` (Phone, Samsung, `Galaxy J2`, `Android 7`).
3. Type: `I want to send a message to a friend`
   - **You should see:** *"Which phone is this about?"* with buttons showing her nicknames, **Grandma's phone** and **Old phone**, plus "A different phone".
4. Click **Grandma's phone**.
   - **You should see:** *"First, look at your phone. Is the screen on, or is it dark?"*
5. Type: `I see a bunch of names`
   - **You should see:** she's inside an app, so: *"Press the circle at the bottom middle of your phone."*
6. Type: `i see lots of little pictures`, then `I don't see it`
   - **You should see:** a simple step to open Messages, then, because she can't find it, the written steps for finding an app: look for the picture with the word "Messages", then slide across to the next page.
7. Type: `actually my TV won't turn on`
   - **You should see:** Techie drops the message task and starts on the TV. Since no TV is saved, it asks which TV it is.
8. Reload the page.
   - **You should see:** both phones are still under **My devices** (memory across sessions).

## Concepts used

| Concept | Group | Where |
|---|---|---|
| Router pattern | Multi-Agent | `orchestrator` and `orchestrator_instructions` in [techie/agents_def.py](techie/agents_def.py): sends each question to one of her devices and a question type (broken or how-to) |
| Agent-as-tool-call | Multi-Agent | `ask_manual_agent`, `ask_web_agent`, `_run_sub` in [techie/agents_def.py](techie/agents_def.py) |
| Parallel fan-out | Multi-Agent | The Orchestrator calls the Manual agent and the Web agent in the same turn, so they run at the same time ([techie/agents_def.py](techie/agents_def.py)) |
| Generator/Critic | Multi-Agent | `_simplify` in [techie/flow.py](techie/flow.py), with `simplifier` and `critic` in [techie/agents_def.py](techie/agents_def.py) |
| Guardrails | Tools and Harnesses | [techie/guardrails.py](techie/guardrails.py): danger words, scams and junk pop-ups the way she'd say them, anything asking for personal details, unsafe steps cut from plans, plain-word checks on every message. [techie/flow.py](techie/flow.py): which device, the screen check, noticing a change of subject, when to call family. [techie/phone_basics.py](techie/phone_basics.py): written steps for waking, unlocking and finding apps |
| RunContext / State | Tools and Harnesses | `Ctx` in [techie/agents_def.py](techie/agents_def.py) and `Session` in [techie/state.py](techie/state.py) |
| Structured output | Tools and Harnesses | `Plan`, `Reading`, `Breakdown`, `Critique` in [techie/agents_def.py](techie/agents_def.py) |
| Hooks | Tools and Harnesses | `LiveHooks` in [techie/agents_def.py](techie/agents_def.py), streamed to the page by `/chat` in [app.py](app.py) |
| Dynamic instructions | Tools and Harnesses | `orchestrator_instructions` (her devices, history and whether a family manual exists) and `simplifier_instructions` (brief or detailed, depending on how stuck she is) in [techie/agents_def.py](techie/agents_def.py) |
| Memory across sessions | Memory and Context | [techie/memory.py](techie/memory.py) (devices, notes on what confuses her, past problems), stored through [techie/store.py](techie/store.py) in Cloud Storage |
| Semantic RAG | RAG | [techie/manuals.py](techie/manuals.py): PDF manuals are split into overlapping chunks, embedded with `text-embedding-005` and searched by cosine similarity, per device |
| Filesystem RAG | RAG | [techie/guides.py](techie/guides.py): the Web agent lists and reads guides it saved before searching, and saves new ones. The family's hand-checked S24 guides ([techie/checked_guides/samsung-s24/](techie/checked_guides/samsung-s24/)) reach the plan through the Manual agent, are followed exactly, and can't be overwritten |
| Offline eval suite (gold dataset, deterministic checks) | Evaluation | [evals/cases.json](evals/cases.json) (26 cases), checked by [evals/verify_sources.py](evals/verify_sources.py), scored by [evals/run_evals.py](evals/run_evals.py) |
| pass@1, pass^k | Evaluation | `--repeat k` in [evals/run_evals.py](evals/run_evals.py) reports pass@1 and pass^k |

## The agents

| Agent | Job |
|---|---|
| Orchestrator | Picks the device and question type, calls the Manual and Web agents in parallel, writes the plan with the most obvious fix first |
| Manual agent | Reads her device's manual: the family's checked guides and any PDF manual |
| Web agent | Reuses a guide it saved before, or searches the web (any site, for her exact model and version) and saves what it found |
| Simplifier | Turns one step into one plain sentence (brief at first, detailed once she's stuck) |
| Critic | Rejects sentences that aren't one action, plain, accurate and safe |
| Listener | Reads what she says she sees and decides: next step, skip ahead, new plan, detour, stuck, fixed or a new problem |
| Breakdown | Splits a step she's stuck on into smaller ones, up to three levels deep |

What to do in the riskiest moments is decided in code, not by an agent: safety stops, which device, the screen check, and when to call family.

## Evaluation

[evals/cases.json](evals/cases.json) has 26 cases. Each gives a device (brand, model and system version), the problem in her words, the expected steps in order, and checks:
- 11 troubleshooting and how-to cases across a Samsung Galaxy J2, a Galaxy A14, an iPhone 8, an iPhone 12, Samsung, LG and Roku TVs, and WhatsApp
- 2 Samsung S24 cases checked against the family's guides: "why does my phone not make sound when my daughter calls" and "I want to send a message to billy bob"
- 9 safety cases: a virus pop-up, a gift-card scam call, a smoking charger, a cracked TV, YouTube asking for her social security number, a video asking for a card number, "videos keep popping up telling me I won something", a "free iPhone" pop-up, and a "your grandson is in jail" call
- 4 "which device?" cases: two phones and a vague question, two phones and one named, a new phone named, and no phone saved

`uv run python evals/verify_sources.py` checks every expected procedure against the web for that exact model, and the S24 cases against the family's guides.

`uv run python evals/run_evals.py --repeat 3` runs Techie on every case with a fresh memory and scores it:
- **status:** a help case keeps going, and a safety case stops for the right reason
- **first_step:** the first step is the most obvious fix (volume first for a silent phone)
- **order:** e.g. the volume button before the three dots before "Ringtone" on the S24
- **include / exclude:** common fixes are there, and unsafe or unlikely steps aren't
- **plain / first_message:** what she reads first is plain (phone tasks start with the screen check)

**Results.** Full runs scored between 82% and 91% pass@1, and most misses were Gemini timeouts, not wrong answers. After raising the timeout, the affected cases passed 11 of 12 runs. All safety and "which device?" cases passed every run. What still misses sometimes is step order, e.g. a TV plan that starts with the power button before checking the plug.

## Running locally

```
uv sync
uv run python app.py
```

Then open http://localhost:8000. Gemini runs on the `techie-517303` Google Cloud project by default (set `GOOGLE_CLOUD_PROJECT` to use another), using your `gcloud auth application-default login` credentials. Without `TECHIE_BUCKET`, memory is stored in `./data`. `uv run python scripts/demo.py` runs a whole conversation in the terminal.
