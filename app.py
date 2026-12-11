"""Techie API. The page at / is the simple question/answer front end; /docs has every endpoint.

Setup (family):   POST /users/{user}/devices, PUT /users/{user}/family, POST /devices/{id}/manual
Her questions:    POST /ask, then POST /sessions/{id}/answer with worked=true/false
"""

import asyncio
import json
import os

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from techie import flow, guides, manuals, memory, translate
from techie.state import Session

app = FastAPI(title="Techie", description="Patient, one-step-at-a-time tech help that knows when to call family.")


class Ask(BaseModel):
    question: str = Field(examples=["Why won't my TV turn on?"])
    user: str = "grandma"


class Answer(BaseModel):
    worked: bool = Field(description="true if the step worked / she managed it")
    note: str = Field(default="", description="anything she said, e.g. 'I can't find the button'")


class Device(BaseModel):
    name: str = Field(examples=["the living room TV"])
    kind: str = Field(examples=["tv"])
    brand: str = Field(examples=["Samsung"])
    model: str = Field(examples=["UN55TU7000"])
    manual_url: str = Field(default="", description="link to the PDF or web manual; downloaded and indexed once")
    os: str = Field(default="", description="operating system and version if known, e.g. 'Android 7.1'; "
                                            "the agent fills it in when empty")


class Family(BaseModel):
    name: str = Field(examples=["Veronica"])
    phone: str = ""


class Note(BaseModel):
    note: str


class ManualLink(BaseModel):
    url: str


STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


@app.get("/", include_in_schema=False)
def index():
    # no-cache: browsers otherwise keep serving an old page after a redeploy
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})


@app.get("/healthz")
def healthz():
    return {"ok": True}


class Chat(BaseModel):
    text: str = Field(default="", description="what she typed; empty when she tapped Yes/No")
    user: str = "grandma"
    session_id: str = Field(default="", description="the conversation so far; empty to start a new one")
    worked: bool | None = Field(default=None, description="set when she tapped Yes (true) or No (false)")
    lang: str = Field(default="en", description="'ru': she reads and writes in Russian")


class Translate(BaseModel):
    texts: list[str]
    to: str = "ru"


@app.post("/translate")
async def translate_texts(body: Translate):
    """The language switch: translate the conversation already on the page."""
    return {"texts": await translate.many(body.texts[:200], "ru" if body.to == "ru" else "en")}


@app.post("/chat")
async def chat(body: Chat):
    """The page's one endpoint. Streams one JSON object per line: each agent event as it happens
    ({"type": "event", ...}), then the reply ({"type": "reply", ...}) or an error."""
    queue: asyncio.Queue = asyncio.Queue()

    def on_event(e: dict) -> None:
        detail = e["detail"]
        if not isinstance(detail, str):
            detail = json.dumps(detail, default=str)
        queue.put_nowait({"type": "event", "agent": e["agent"], "event": e["event"], "detail": detail[:1500]})

    async def run() -> None:
        try:
            if body.lang == "ru":
                body.text = await translate.to_english(body.text)
            if body.session_id and body.worked is not None:
                s = await flow.answer(body.session_id, body.worked, body.text, on_event)
            elif body.session_id:
                s = await flow.message(body.session_id, body.text, on_event)
            else:
                s = await flow.ask(body.user, body.text, on_event)
            if s is None:
                queue.put_nowait({"type": "error", "message": "That conversation was not found. Please ask again."})
            else:
                reply = s.public()
                if body.lang == "ru":
                    reply = await translate.reply_to_russian(reply)
                queue.put_nowait({"type": "reply", **reply})
        except Exception as e:  # show it on the page instead of hanging
            queue.put_nowait({"type": "error", "message": f"Something went wrong: {e}"})

    task = asyncio.create_task(run())

    async def stream():
        try:
            while True:
                item = await queue.get()
                yield json.dumps(item) + "\n"
                if item["type"] in ("reply", "error"):
                    break
        finally:
            task.cancel()  # the page closed the stream: stop the agents and stop spending tokens

    return StreamingResponse(stream(), media_type="application/x-ndjson")


@app.post("/ask")
async def ask(body: Ask):
    s = await flow.ask(body.user, body.question)
    return s.public()


@app.post("/sessions/{session_id}/answer")
async def answer(session_id: str, body: Answer):
    s = await flow.answer(session_id, body.worked, body.note)
    if s is None:
        raise HTTPException(404, "no such session")
    return s.public()


@app.get("/sessions/{session_id}")
def session(session_id: str, trace: bool = False):
    s = Session.load(session_id)
    if s is None:
        raise HTTPException(404, "no such session")
    out = s.public()
    out["attempts"] = [a.__dict__ for a in s.attempts]
    if trace:
        out["plan"] = s.plan
        out["trace"] = s.trace
    return out


@app.get("/users/{user}")
def profile(user: str):
    p = memory.profile(user)
    for d in p["devices"]:
        d["has_manual"] = manuals.has_manual(d["id"])
    return p


@app.get("/users/{user}/manuals")
def all_manuals(user: str):
    """Every manual Techie has for her devices, exactly as stored: the family's checked guides
    (markdown) and any PDF manual, page by page."""
    out = []
    for d in memory.profile(user)["devices"]:
        family = [{"name": g["name"], "markdown": g["text"]} for g in guides.checked_guides(d["id"])]
        pdf = manuals.pages(d["id"])
        # Instructions the Web agent found online and saved for this device.
        web = [{"name": g["name"], "markdown": guides.read_guide(g["name"]) or ""}
               for g in guides.list_guides(d["id"]) if not g["name"].startswith(guides.GENERAL + "/")]
        out.append({"device": {k: d.get(k, "") for k in ("id", "name", "kind", "brand", "model", "os")},
                    "family": family, "web": [w for w in web if w["markdown"]], "pdf": pdf})
    return out


@app.post("/users/{user}/devices")
async def add_device(user: str, body: Device):
    device = memory.add_device(user, body.name, body.kind, body.brand, body.model, body.os)
    manual = None
    if body.manual_url:
        try:
            manual = await manuals.ingest(device["id"], body.manual_url)
        except Exception as e:  # the device is still saved; the manual can be retried
            manual = {"error": str(e)}
    return {"device": device, "manual": manual}


@app.delete("/users/{user}/devices/{device_id}")
def remove_device(user: str, device_id: str):
    return memory.remove_device(user, device_id)


@app.post("/devices/{device_id}/manual")
async def add_manual(device_id: str, body: ManualLink):
    try:
        return await manuals.ingest(device_id, body.url)
    except Exception as e:
        raise HTTPException(400, f"could not index that manual: {e}")


@app.put("/users/{user}/family")
def set_family(user: str, body: Family):
    return memory.set_family(user, body.name, body.phone)


@app.post("/users/{user}/notes")
def add_note(user: str, body: Note):
    memory.add_note(user, body.note)
    return memory.profile(user)["notes"]


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
