"""Web search through Gemini's Google Search grounding, kept to official support sites.

The answer is only returned if at least one of the pages Gemini grounded it on is on an allowed
domain. Otherwise the web agent is told nothing trustworthy was found.
"""

from urllib.parse import urlparse

import litellm

from . import config


def _allowed(domain: str) -> bool:
    domain = domain.lower().removeprefix("www.")
    return any(domain == d or domain.endswith("." + d) for d in config.ALLOWED_DOMAINS)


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
        "Find official step-by-step instructions for this, from the manufacturer's or the app's own "
        f"support pages (for example {', '.join(config.ALLOWED_DOMAINS[:8])}). "
        "List the steps exactly, numbered, and name the buttons and menu items as they appear on the device. "
        f"Do not use forums or blogs.\n\nQuestion: {query}"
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
    trusted = [s for s in sources if _allowed(s["domain"])]
    if not trusted:
        return {"found": False, "answer": "",
                "rejected_domains": sorted({s["domain"] for s in sources}),
                "note": "Nothing from an official support site. Do not guess; report NOT FOUND ONLINE."}
    return {"found": True, "answer": answer,
            "sources": list(dict.fromkeys(s["domain"] for s in trusted))[:5],
            "rejected_domains": sorted({s["domain"] for s in sources if not _allowed(s["domain"])})}
