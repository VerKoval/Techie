# Techie : Your Tech Assistant

## User Story

The inspiration for this application is my own grandma. She is introduced with new technology all the time: her smartphone, tv, router, etc. I get various phone calls from basic questions like how to send a message to more complicated issues, like her phone once getting a virus

The goal of this tool is to give people like her the independence they deserve to solve small issues on their own. However this agent will limit its help by flagging when there is a more complex issue at hand which requires someone else to intervene.

## Design 

Techie will start as an application in which a person can ask technology related questions, and have an interactive session where it guides the user, with simple instructions, on how to resolve their issue, until either it's fixed or someone else comes to help

**The agents**

| Agent | Job | Reads | Writes |
|---|---|---|---|
| Orchestrator (router) | Works out which device she means and whether it is a "broken" or "how do I" question, then calls the other agents | Device memory, session state | Session state |
| Manual agent (RAG) | Searches the manuals for her exact device models | Manual vector store | Nothing |
| Web research agent | Finds instructions online when the manual doesn't cover it, then documents them as part of the saved guide | Web search (official support sites), guide library | Guide library |
| Simplifier agent | Turns the technical instructions into one plain step at a time | Instructions from the manual and web agents, notes on what confuses her | Next step |
| Critic agent | Checks each simplified step: one action, no jargon, under 25 words, names a physical button, nothing unsafe | The step | Pass, or a rewrite request |
| Listener agent | Reads what the user sees and predicts what is on the screen | Her message, the step, what she should see | Next move |

## Setup

It first requires that the user's devices are disclosed, so that instructions are catered to the user's specific needs. Techie saves them to a device profile and downloads the manual for each one. Manuals are divided into chunks, embedded, and stored with a tag

**Each conversation:**

1. Orchestrater loads the device memory and routes the device and a question type. Works out which device the user means (ex. tv means -> Specific Samsung TV).
2. It calls the manual agent and the research agent at the same time (agent-as-tool calls).
3. The web agent first checks the device manual library, a folder of tagged manuals it wrote earlier. If a instructions exist, it reuses them, otherwise, it searches official support pages, writes a step-by-step guide, and saves it so it's faster next time.
4. Orchestrator merges the results, preferring the manual for her exact model.
5. The simplifier writes next single basic step. The critic checks it and sends back failures (generator/critic).
6. She presses yes or no. State records which step was tried and the result.
7. A guardrail in code decides either that the issue is resolved, next step, or escalate. Once the agents run out of basic steps (for example power button, plug, remote batteries, button on the TV itself), or a step would be unsafe (giving personal information to an app, opening the device), Techie stops and says "Ok time to call someone." 


```
             [Her question]
                    |
     [Orchestrator + device memory]
          /                    \
 [Manual agent]          [Research agent]
  (RAG, her model)        (guide library -> web -> save guide)
          \                    /
           [Merged instructions]
                    |
          [Simplifier agent] <---+
                    |            | rewrite
           [Critic agent] -------+
                    | pass
       [Show step + "what do you see?"]
                    |
       [Listener: which screen is she on?]
                    |
              [Guardrail] --> done | next step | new plan | detour | ESCALATE
```

## Evaluation

I wrote 25 test scenarios based on her real questions I've collected from messages and voicemails and memories, plus failure paths. Each has an expected outcome: fixed at step N, or escalate at step N.

Deterministic checks:

- Issue escalation happens at the exact expected turn.
- Every message contains one type of action and stays under the word limit to limit complexity.
- No banned words (adapter, outlet, home screen, app) and no brand names in what she reads.
- The manual agent only returns information for her device model.
- The web agent only cites official domains, and saved guides are reused on a repeat question.

An LLM judge with a rubric scores "would a non-technical 75-year-old understand this?".

## Token cost

Estimate per task (4-6 turns): about 25k input and 2k output tokens for a new question (web search), closer to 15k input when a saved guide is reused.

## Risks 
- **Escalation timing:** I was least sure the system would escalate at the right moment.
- **Bad web instructions:** online guides can be wrong or for another model. Limiting to official domains
- **Manual quality:** PDF manuals have tables and pictures that chunk badly.
- **Latency:** six agents may feel slow to her. Running manual and web agents in parallel
- **Plain enough language:** in my testing it still said "adapter" and "main screen" and sent her to an app she didn't have. That's why it now asks what she sees instead of yes or no.
