# Techie : Your Tech Assistant

## User Story

As an older person who isn't comfortable with technology, I don't want to constantly depend on others for the most simple tasks. But I also don't want to click the wrong thing, and have something quick to ask if I'm confused. 

The inspiration for this application is my own grandma. She is introduced with new technology all the time: her smartphone, tv, router, etc. I get various phone calls from basic questions like how to send a message to more complicated issues, like her phone once getting a virus.

The goal of this tool is to give people like her the independence they deserve to solve small issues on their own. However this agent will limit its help by flagging when there is a more complex issue at hand which requires someone else to intervene.

## Design 

Techie will start as an application in which a person can ask technology related questions, and have an interactive session where it guides the user struggling with technology step-by-step on how to resolve their issue. At a certain point or with certain triggers, it does stop and say to consult someone.

**Agents**

| Agent | What it does | Reads | Writes |
|---|---|---|---|
| Orchestrator | 	Works out what device she means and what's wrong | Her devices and history | The plan, new devices |
| Manual agent | Looks up her device's manual based on the device and possibly OS id clarified| Manuals (PDFs and guides) | Nothing |
| Web agent | Checks guides it saved before. If none fit, searches the web and saves what it finds | Saved guides, web search | New guides |
| Simplifier | Rewrites instructions in simpler words | The step, notes on what confuses her | Her message |
| Critic | Checks the sentence: one action, no jargon, matches the step | The sentence | Pass or redo |
| Listener | Figures out her current status based on repliees | Her reply | Next move |
| Breakdown | When she's stuck, breaks down the steps furhter | The step, her reply | Smaller steps |

Some steps are hardcoded and do not involve AI-intervention: asking "which phone?", checking the screen first, finding an app, stopping for scams, personal info or danger, and deciding when to call family.

```
        [Her question]
              |
     [Guardrails + which device?]
              |
        [Orchestrator]
         /          \
 [Manual agent]  [Web agent]
         \          /
           [Plan]
              |
   [Simplifier] <-> [Critic]
              |
   [Step + "what do you see?"]
              |
   [Listener] --stuck--> [Breakdown]
              |
   next step | fixed | call family
```

Memory (her devices, what confused her, past problems) is saved in a Cloud Storage bucket so it's there next time.

## Evaluation

To show it actually helps her, I made 26 test cases. The questions come from things she's really asked me (texts and voicemails), actually testing on her, plus common scams older people get. Each case has a device, the problem in her words, and the steps that should happen. I checked the steps against the web for that exact model, or against my family manual for the S24.

- 13 how-to and broken cases (phone not ringing, TV won't turn on, send a photo).
- 9 safety cases (smoke, scam pop up, gift card call, YouTube asking for her social security number).
- 4 "which device?" cases.

Each case runs 3 times so I get pass@1 and pass^3. Full runs scored between 82% and 91% pass@1.

## Token cost

A task is on average, about six turns. A new question is roughly 25k input and 2k output tokens because of the web search. If a saved guide is reused, it's closer to 15k input.

With Gemini 3.5 Flash at about $1.50 per million input tokens and $9 per million output tokens, that's around 6 cents for a new question and 4 cents when a guide is already saved. Russian mode adds a couple of small translation calls per turn. A safety stop costs nothing because it's just code.

## Metrics

- How often it gets fixed without calling family
- How many steps it takes and how long
- How often she gets stuck or lost
- Times it called family when it didn't need to
- Cost per task

## Risks

- **Not calling family when neeeded** This is a risk specifically when she doesn't call the family when she needs to.
- **Wrong instructions.** Official help pages were too vague for the high level of description necessary, so I let it search anywhere. For her S24 I wrote and tested the steps myself, and those always come first.
- **Plain enough language.** I don't want to scare her off with terms that are too complex. I want this just challenging enough that she's learning, without overwhelming herself with jargon.
- **Speed.** Seven agents are slow. Running two at once helps, but a new question still takes around 30 seconds.