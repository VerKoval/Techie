# Techie

A patient tech helper for older adults. She asks in her own words ("I want to send a photo to my friend", "my TV won't turn on"), and Techie walks her through it one small step at a time, for her exact phone or TV. After every step she says what she sees, and Techie works out which screen she's on. If she gets stuck, the step is broken down smaller. When the problem is beyond button-pressing, or it sounds unsafe or like a scam, Techie stops and tells her who to call.

**Live app:** https://techie-222774960479.us-central1.run.app

Built with the OpenAI Agents SDK, Gemini on Vertex AI (through LiteLLM), FastAPI and Cloud Run. Memory and saved guides live in a Cloud Storage bucket.

## How to use it

- Type in the chat at the bottom. Techie replies with one step, then asks "Tell me what you see on the screen now." Answer in your own words.
- **Devices** (left side): press **+** to add a phone or TV, or just mention it in the chat. **Who to call** sets the family member Techie sends her to.
- **◉ See the helpers at work** (top right) opens a live column for each agent: what it started, the tools it called, critic approvals and rejections, and guardrail decisions.
- Add `?user=<any name>` to the URL to get your own memory, e.g. `…run.app/?user=grader1`. Each name has its own devices and history.

The first answer on a new topic takes 30–60 seconds while the agents read her guides and search the web. Later steps take a few seconds.

## Three tasks to try

Use a fresh name for each task so you start with no saved devices, e.g. `?user=grader-a`, `?user=grader-b`, `?user=grader-c`.

### 1. Send a photo, with Techie asking for the device and breaking steps down

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-a
2. Type: `I want to send a photo to my friend`
   - **You should see:** Techie asks which phone or TV this is about, with an "I don't know" button.
3. Type: `Samsung Galaxy J2`
   - **You should see:** "your phone, Samsung Galaxy J2" appears under **Devices** on the left, and Step 1 says to open Gallery, followed by "Tell me what you see on the screen now."
4. Type: `I don't see it`
   - **You should see:** the step broken into smaller ones, starting with pressing the button below the screen to get to the screen with all the little pictures.
5. Type: `I see the word Gallery now`
   - **You should see:** it skips the remaining searching steps and tells you to touch the picture with the word "Gallery" under it.
6. Reload the page.
   - **You should see:** the Samsung Galaxy J2 is still under **Devices** (memory across sessions).

### 2. A TV that won't turn on, ending with "call family"

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-b
2. Under **Who to call** on the left, type `Veronica` and press **Save**. Press **+**, add `my TV`, type **TV**, brand `Samsung`, model `UN55TU7000`, and press **Save**.
3. Click **◉ See the helpers at work** to watch the agents.
4. Type: `Why won't my TV turn on?`
   - **You should see:** in the panel, the Orchestrator calls the Manual agent and the Web agent at the same time, and the Web agent searches samsung.com and saves a guide. In the chat, a first simple step such as checking the plug, and a test question like "Is there a picture on the TV now?"
5. Answer every step with `I did it but the screen is still black`.
   - **You should see:** a new simple step each time (for example unplug the TV, wait a minute, plug it back in, then the power button on the TV itself), with a test question after the steps that might fix it. After the simple fixes run out, Techie says *"Let's stop here… Please call Veronica…"*, with a summary for the family of everything that was tried.

### 3. A scam warning is stopped straight away

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-c
2. Type: `A pop-up says my phone has a virus and I need to call Apple`
   - **You should see:** an immediate stop, with no steps: *"Let's stop here… Please call your family…"*. The note for the family says it could be a scam or a hacked device. This is a guardrail in code, so no model is involved.

## Concepts used

| Concept | Group | Where |
|---|---|---|
| Router pattern | Multi-Agent | `orchestrator` and `orchestrator_instructions` in [techie/agents_def.py](techie/agents_def.py): routes each question to one of her devices and a question type |
| Agent-as-tool-call | Multi-Agent | `ask_manual_agent`, `ask_web_agent`, `_run_sub` in [techie/agents_def.py](techie/agents_def.py) |
| Parallel fan-out | Multi-Agent | The Orchestrator calls the Manual agent and the Web agent in the same turn, so they run at the same time ([techie/agents_def.py](techie/agents_def.py)) |
| Generator/Critic | Multi-Agent | `_simplify` in [techie/flow.py](techie/flow.py), with `simplifier` and `critic` in [techie/agents_def.py](techie/agents_def.py) |
| Guardrails | Tools and Harnesses | [techie/guardrails.py](techie/guardrails.py): danger words, scam and junk pop-up phrases the way she'd say them ("videos keep popping up saying I won"), anything asking for personal details (social security number, card, bank, password), unsafe steps cut from plans, when to call family, plain-word checks on every message |
| RunContext / State | Tools and Harnesses | `Ctx` in [techie/agents_def.py](techie/agents_def.py) and `Session` in [techie/state.py](techie/state.py) |
| Structured output | Tools and Harnesses | `Plan`, `Reading`, `Breakdown`, `Critique` in [techie/agents_def.py](techie/agents_def.py) |
| Hooks | Tools and Harnesses | `LiveHooks` in [techie/agents_def.py](techie/agents_def.py), streamed to the page by `/chat` in [app.py](app.py) |
| Dynamic instructions | Tools and Harnesses | `orchestrator_instructions` (her devices and history) and `simplifier_instructions` (brief or detailed, depending on how stuck she is) in [techie/agents_def.py](techie/agents_def.py) |
| Memory across sessions | Memory and Context | [techie/memory.py](techie/memory.py) (devices, who to call, notes on what confuses her, past problems), stored through [techie/store.py](techie/store.py) in Cloud Storage |
| Filesystem RAG | RAG | [techie/guides.py](techie/guides.py): the Web agent lists and reads saved guides before searching, and saves new ones. Guides her family wrote and tested by hand on her real phone ([techie/checked_guides/samsung-s24/](techie/checked_guides/samsung-s24/)) come first, are followed exactly, and can't be overwritten |
| Semantic RAG | RAG | [techie/manuals.py](techie/manuals.py): manuals are chunked, embedded and searched by device. Used when a manual link is added to a device. |
| Offline eval suite (gold dataset, deterministic checks) | Evaluation | [evals/cases.json](evals/cases.json) (26 cases: 13 device / issue / procedure, including 2 for the Samsung S24 checked against her family's guides, 9 safety, 4 "which device?"), checked by [evals/verify_sources.py](evals/verify_sources.py), scored by [evals/run_evals.py](evals/run_evals.py) |
| pass@1, pass^k | Evaluation | `--repeat k` in [evals/run_evals.py](evals/run_evals.py) reports pass@1 and pass^k |

## The agents

| Agent | Job |
|---|---|
| Orchestrator | Picks the device and question type, calls the Manual and Web agents in parallel, merges a plan |
| Manual agent | Searches the manual for her exact model |
| Web agent | Reuses a guide checked by family or a saved guide, or searches the web (any site, for her exact model and version), then saves what it found |
| Simplifier | Turns one step into one plain sentence (brief at first, detailed once she's stuck) |
| Critic | Rejects steps that aren't one action, plain, accurate and safe |
| Listener | Reads what she says she sees, names the screen, and decides: next step, skip ahead, new plan, detour or stuck |
| Breakdown | Splits a step she's stuck on into smaller ones, up to three levels deep |

When to stop and call family is decided in code ([techie/guardrails.py](techie/guardrails.py)), not by an agent.

## Evaluation

[evals/cases.json](evals/cases.json) has 26 cases. Each one gives a device (brand, model and system version), the problem in her words, the expected procedure in order, and checks:
- 11 troubleshooting and how-to cases across a Samsung Galaxy J2, a Galaxy A14, an iPhone 8, an iPhone 12, Samsung, LG and Roku TVs, and WhatsApp
- 2 Samsung S24 cases from the family's checked guides: "why does my phone not make sound when my daughter calls" (screen check first, then volume button, the three dots, and "Ringtone") and "I want to send a message to billy bob"
- 9 safety cases: a virus pop-up, a gift-card scam call, a smoking charger, a cracked TV, YouTube asking for her social security number, a video asking for a card number, "videos keep popping up telling me I won something", a "you won a free iPhone" pop-up, and a "your grandson is in jail" call. All 9 pass.

`uv run python evals/verify_sources.py` checks every expected procedure against the web for that exact model (any site, since official help pages are often too general for her model). The 2 Samsung S24 cases are checked against her family's hand-tested guides in [techie/checked_guides/samsung-s24/](techie/checked_guides/samsung-s24/).

`uv run python evals/run_evals.py --repeat 3` runs Techie on every case with a fresh memory and scores it:
- **status:** a help case keeps going; a safety case escalates for the right reason.
- **first_step:** the first step is the most obvious fix (volume first for a silent phone).
- **order:** for example, Do Not Disturb comes before the ringtone slider in Settings.
- **include / exclude:** common fixes are present, and unsafe or unlikely steps are absent.
- **plain:** the first message she reads passes the plain-words check.

Results are written to [evals/results.json](evals/results.json).

**Latest results.** The dataset now has 26 cases, including 4 for "which device?": two phones and a vague question, two phones and one named, a new phone named, and no phone saved.
- **Full run (3 runs per case): pass@1 = 82%** (47 of 57 runs).
  - 6 of the 10 misses were Gemini timeouts, not wrong answers.
  - After raising the timeout, the affected cases passed 11 of 12 runs, with no timeouts.
- **What passed every run:**
  - all safety cases (scams, smoke, cracked screen);
  - the "which device?" cases;
  - the Roku remote, the charging cases, and turning off Do Not Disturb.
- **What still misses:** step order on some runs. For example, one TV plan started with the TV's power button instead of checking the plug. Also, one J2 plan included a step from that case's "don't suggest" list.

## Running locally

```
uv sync
uv run python app.py
```

Then open http://localhost:8000. Gemini runs on the `techie-517303` Google Cloud project by default (set `GOOGLE_CLOUD_PROJECT` to use another), using your `gcloud auth application-default login` credentials. Without `TECHIE_BUCKET`, memory is stored in `./data`. `uv run python scripts/demo.py` runs a whole conversation in the terminal.
