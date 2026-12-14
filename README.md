# Techie

Techie helps older people with their phone and TV. You ask in your own words, like "my phone makes no noise when people call", and it gives you one simple step at a time for your exact device. After each step you say what you see on the screen. If you're stuck it breaks the step down more. If it's unsafe, a scam, or more than pressing buttons, it stops and tells you to call family.

I built it for my grandma.

Live app: https://techie-222774960479.us-central1.run.app

It uses the OpenAI Agents SDK with Gemini on Vertex AI (through LiteLLM), FastAPI, and Cloud Run. Every push to GitHub redeploys it. Memory and saved guides are kept in a Cloud Storage bucket.

## How to use it

- Type in the chat box or click one of the example questions. Techie answers with one step and asks what you see. Just answer normally.
- My devices (left side): press + to add a phone or TV. You can also just mention it in the chat.
- Manuals (top): shows the manuals Techie has for each device. For the Samsung S24 that's a manual my family wrote and tested by hand. It also shows guides the Web agent found and saved.
- EN / RU (top): switches everything to Russian, including the chat.
- See the helpers at work (top): opens a panel you can drag around that shows what each agent is doing live.
- Add `?user=yourname` to the link to get your own memory. Without it everyone shares one profile.

The first answer to a new question takes about 30 to 60 seconds because the agents look things up. After that each step is a few seconds.

## Three tasks to try

Use a different name for each one so you start with no devices saved.

### 1. Scam warning

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-a
2. Click the first example, "YouTube is asking for my social security number" (or type it).

It should stop right away with no steps. It says not to type anything in, that real companies don't ask for that, and to call family. This check is plain code, so it's instant and no AI runs.

3. If you want, also try `videos keep popping up telling me i won something`. You get a different warning telling her not to press anything or call any number it shows.

### 2. Silent phone on a Samsung S24

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-b
2. Press + and add a phone: name `Grandma's phone`, type Phone, brand `Samsung`, model `S24`, system `Android 14 (One UI 6.1)`. Save.
3. Open "See the helpers at work", then type `My phone makes no noise when people call`

In the panel the Manual agent and Web agent start at the same time, and the Manual agent reads the family manual. In the chat it asks "First, look at your phone. Is the screen on, or is it dark?"

4. Type `dark`. It tells you to press the short button on the right side, under the long volume button.
5. Type `which button`. It explains the long one is volume and to use the short one, and it stays on the same step.
6. Type `ok i see the time`, then `i see lots of little pictures`. It tells you how to unlock the phone, then follows the family manual: press the top of the volume button, touch the three dots on the bar that pops up, and slide the Ringtone bar all the way up. Then it asks you to test it with a call.
7. Click Manuals. You should see the S24 family manual with numbered steps.

### 3. Two phones, finding an app, and changing the subject

1. Open https://techie-222774960479.us-central1.run.app/?user=grader-c
2. Add two phones with +: `Grandma's phone` (Samsung, `S24`, `Android 14`) and `Old phone` (Samsung, `Galaxy J2`, `Android 7`).
3. Type `I want to send a message to a friend`. It asks which phone, with buttons for "Grandma's phone" and "Old phone" (the nicknames, not the brand).
4. Click "Grandma's phone". It asks if the screen is on or dark.
5. Type `I see a bunch of names`. That means you're inside an app, so it says to press the circle at the bottom middle of the phone.
6. Type `i see lots of little pictures`, then `I don't see it`. It tells you to open Messages, and when you can't find it, it walks you through looking for it and sliding to the next page.
7. Type `actually my TV won't turn on`. It drops the message task and starts on the TV. There's no TV saved, so it asks which TV.
8. Reload the page. Both phones are still there, because devices are saved between visits.

## Concepts used

| Concept | Group | Where |
|---|---|---|
| Router pattern | Multi-Agent | `orchestrator` and `orchestrator_instructions` in [techie/agents_def.py](techie/agents_def.py). Picks her device and whether it's broken or a how-to |
| Agent-as-tool-call | Multi-Agent | `ask_manual_agent`, `ask_web_agent`, `_run_sub` in [techie/agents_def.py](techie/agents_def.py) |
| Parallel fan-out | Multi-Agent | The Orchestrator calls the Manual agent and Web agent in the same turn so they run together ([techie/agents_def.py](techie/agents_def.py)) |
| Generator/Critic | Multi-Agent | `_simplify` in [techie/flow.py](techie/flow.py), with `simplifier` and `critic` in [techie/agents_def.py](techie/agents_def.py) |
| Guardrails | Tools and Harnesses | [techie/guardrails.py](techie/guardrails.py) has the danger, scam and personal info checks, cuts unsafe steps, and checks every message for plain words. [techie/flow.py](techie/flow.py) has which device, the screen check, changing the subject, and when to call family. [techie/phone_basics.py](techie/phone_basics.py) has the fixed steps for waking, unlocking and finding apps |
| RunContext / State | Tools and Harnesses | `Ctx` in [techie/agents_def.py](techie/agents_def.py) and `Session` in [techie/state.py](techie/state.py) |
| Structured output | Tools and Harnesses | `Plan`, `Reading`, `Breakdown`, `Critique` in [techie/agents_def.py](techie/agents_def.py) |
| Hooks | Tools and Harnesses | `LiveHooks` in [techie/agents_def.py](techie/agents_def.py), sent to the page by `/chat` in [app.py](app.py) |
| Dynamic instructions | Tools and Harnesses | `orchestrator_instructions` (her devices, history, whether there's a family manual) and `simplifier_instructions` (short or detailed depending on how stuck she is) in [techie/agents_def.py](techie/agents_def.py) |
| Memory across sessions | Memory and Context | [techie/memory.py](techie/memory.py) (devices, what confuses her, past problems), saved through [techie/store.py](techie/store.py) to Cloud Storage |
| Semantic RAG | RAG | [techie/manuals.py](techie/manuals.py). PDF manuals are split into chunks, embedded with `text-embedding-005`, and searched by similarity for her device |
| Filesystem RAG | RAG | [techie/guides.py](techie/guides.py). The Web agent reads guides it saved before searching, and saves new ones. The family's S24 guides are in [techie/checked_guides/samsung-s24/](techie/checked_guides/samsung-s24/) and go through the Manual agent |
| Offline eval suite | Evaluation | [evals/cases.json](evals/cases.json) (26 cases), checked by [evals/verify_sources.py](evals/verify_sources.py), scored by [evals/run_evals.py](evals/run_evals.py) |
| pass@1, pass^k | Evaluation | `--repeat k` in [evals/run_evals.py](evals/run_evals.py) |

## The agents

| Agent | Job |
|---|---|
| Orchestrator | Picks the device and type of question, calls the Manual and Web agents together, and makes the plan with the most obvious fix first |
| Manual agent | Reads her device's manual (the family guides and any PDF) |
| Web agent | Uses a guide it saved before, or searches the web for her exact model and saves what it finds |
| Simplifier | Turns a step into one plain sentence |
| Critic | Sends the sentence back if it's not one action, plain, correct and safe |
| Listener | Reads what she says she sees and decides what to do next |
| Breakdown | Splits a step into smaller ones when she's stuck |

The most important decisions are made in code, not by an agent: the safety stops, which device, the screen check, and when to call family.

## Evaluation

[evals/cases.json](evals/cases.json) has 26 cases. Each one has a device, the problem in her words, the steps that should happen, and checks.

- 11 how-to and broken cases on a Galaxy J2, Galaxy A14, iPhone 8, iPhone 12, Samsung, LG and Roku TVs, and WhatsApp
- 2 Samsung S24 cases checked against the family manual
- 9 safety cases, like a virus pop up, a gift card scam call, a smoking charger, and YouTube asking for her social security number
- 4 cases where it has to ask which device

`uv run python evals/verify_sources.py` checks each case's steps against the web for that model, and the S24 cases against the family manual.

`uv run python evals/run_evals.py --repeat 3` runs every case 3 times with a fresh memory and checks that the outcome is right, the first step is the most obvious one, the steps are in the right order, the right steps are there and the wrong ones aren't, and the first message is in plain words.

Full runs scored between 82% and 91% pass@1. Most misses were Gemini timing out, not wrong answers. After raising the timeout the affected cases passed 11 of 12 runs. The safety and which-device cases passed every time. What still goes wrong sometimes is step order, like a TV plan starting with the power button before checking the plug.

## Running it locally

```
uv sync
uv run python app.py
```

Then open http://localhost:8000. It uses the `techie-517303` Google Cloud project by default (set `GOOGLE_CLOUD_PROJECT` to change it) and your `gcloud auth application-default login` credentials. Without `TECHIE_BUCKET`, memory is saved in `./data`. `uv run python scripts/demo.py` runs a full conversation in the terminal.
