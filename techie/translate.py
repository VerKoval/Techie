"""Russian mode: her words are translated to English before the agents see them, and Techie's
reply is translated back. The agents, guardrails and checked guides all keep working in English,
so the safety checks still catch scams and danger words she types in Russian."""

import json
import re

import litellm

from . import config

CYRILLIC = re.compile(r"[Ѐ-ӿ]")


async def _ask(prompt: str) -> str:
    r = await litellm.acompletion(model=config.FAST_MODEL_NAME, messages=[{"role": "user", "content": prompt}],
                                  vertex_location=config.VERTEX_LOCATION, timeout=60, num_retries=2)
    return (r.choices[0].message.content or "").strip()


async def to_english(text: str) -> str:
    """Only translates if she wrote in Russian (device ids and English pass through)."""
    if not text or not CYRILLIC.search(text):
        return text
    out = await _ask("Translate this message from an older woman about her phone or TV into plain English. "
                     "Keep the meaning exactly, including any mention of codes, money, pop-ups, smoke or danger. "
                     f"Reply with the translation only.\n\n{text}")
    return out or text


async def to_russian(texts: list[str]) -> list[str]:
    """Translate several bits of Techie's reply in one call. Falls back to English on any problem."""
    items = [t or "" for t in texts]
    if not any(items):
        return items
    prompt = (
        "Translate each string in this JSON list into simple, warm, everyday Russian for an older woman "
        "who is not comfortable with technology. Words that appear on her screen (in quotes, like \"Messages\", "
        "\"Settings\", \"Ringtone\") stay in English exactly as written, in quotes, because that is what her "
        "phone shows. Keep line breaks. Reply with a JSON list of the same length and nothing else.\n\n"
        + json.dumps(items, ensure_ascii=False))
    try:
        out = await _ask(prompt)
        out = re.sub(r"^```(?:json)?\s*|\s*```$", "", out)
        result = json.loads(out)
        if isinstance(result, list) and len(result) == len(items):
            return [str(r) if t else "" for r, t in zip(result, items)]
    except Exception:
        pass
    return items


async def reply_to_russian(reply: dict) -> dict:
    keys = [k for k in ("message", "question", "family_summary") if reply.get(k)]
    choices = reply.get("choices") or []
    texts = [reply[k] for k in keys] + [c.get("label", "") for c in choices]
    done = await to_russian(texts)
    reply = dict(reply)
    for k, t in zip(keys, done[:len(keys)]):
        reply[k] = t
    reply["choices"] = [{**c, "label": t} for c, t in zip(choices, done[len(keys):])]
    return reply


async def many(texts: list[str], to: str) -> list[str]:
    """For the page's language switch: translate what is already in the chat."""
    if to == "ru":
        return await to_russian(texts)
    items = [t or "" for t in texts]
    if not any(CYRILLIC.search(t) for t in items):
        return items
    prompt = ("Translate each string in this JSON list into plain, simple English. Keep words in quotes that "
              "appear on a phone screen exactly as written. Keep line breaks. Reply with a JSON list of the same "
              "length and nothing else.\n\n" + json.dumps(items, ensure_ascii=False))
    try:
        out = re.sub(r"^```(?:json)?\s*|\s*```$", "", await _ask(prompt))
        result = json.loads(out)
        if isinstance(result, list) and len(result) == len(items):
            return [str(r) if t else "" for r, t in zip(result, items)]
    except Exception:
        pass
    return items
