"""Web search through Gemini's Google Search grounding, from any site.

Official help pages are often too general or out of date for her exact model, so any page can be
used (forums, how-to sites, video descriptions) as long as the steps are for her model and system
version. An answer is only returned if Gemini actually grounded it on web pages.
"""

from urllib.parse import urlparse

import litellm

from . import config


def _grounding(response) -> list[dict]:
    meta = getattr(response, "vertex_ai_grounding_metadata", None)
    if meta is None:
        meta = (getattr(response, "_hidden_params", None) or {}).get("vertex_ai_grounding_metadata")
    if isinstance(meta, dict):
        meta = [meta]
    sources = []
    for m in meta or []:
        for chunk in m.get("groundingChunks", []) or []:
            web = chunk.get("web") or {}
            uri, title = web.get("uri", ""), web.get("title", "")
            # Grounding URIs are redirect links; the title is the page's domain.
            domain = title if "." in title and " " not in title else urlparse(uri).hostname or ""
            sources.append({"domain": domain, "uri": uri})
    return sources


async def search(query: str) -> dict:
    prompt = (
        "Find step-by-step instructions that really work for this exact device model and system version. "
        "Any site is fine (help pages, forums, how-to sites, video descriptions): prefer people who did it "
        "on this exact model, and say which model and version the steps are for. "
        "List the steps exactly, numbered, and name the buttons and menu items as they appear on the device."
        f"\n\nQuestion: {query}"
    )
    response = await litellm.acompletion(
        model=config.MODEL_NAME,
        messages=[{"role": "user", "content": prompt}],
        tools=[{"googleSearch": {}}],
        vertex_location=config.VERTEX_LOCATION,
        timeout=90,
        num_retries=4,
    )
    answer = response.choices[0].message.content or ""
    sources = _grounding(response)
    if not sources or not answer.strip():
        return {"found": False, "answer": "",
                "note": "No web pages backed this up. Do not guess; report NOT FOUND ONLINE."}
    return {"found": True, "answer": answer,
            "sources": list(dict.fromkeys(s["domain"] for s in sources))[:5]}
