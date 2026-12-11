"""Semantic RAG over device manuals.

When family adds a device with a manual link, the manual is downloaded once, split into chunks,
embedded on Vertex and stored under the device id. Searches only ever look inside the manual
for the device she is asking about.
"""

import io
import math
import re

import httpx
import litellm

from . import config, store

MAX_BYTES = 40_000_000
CHUNK_CHARS = 1200
OVERLAP = 200
EMBED_BATCH = 20


def _key(device_id: str) -> str:
    return f"manuals/{store.slug(device_id)}.json"


def has_manual(device_id: str) -> bool:
    return store.read_text(_key(device_id)) is not None


async def _fetch_pages(url: str) -> list[tuple[int, str]]:
    """Download a manual and return (page number, text) pairs. HTML pages count as page 1."""
    if not re.match(r"^https?://", url):
        raise ValueError("the manual link must start with http:// or https://")
    async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
        r = await client.get(url, headers={"User-Agent": "techie-manual-fetcher/0.1"})
        r.raise_for_status()
        data = r.content
    if len(data) > MAX_BYTES:
        raise ValueError("that manual is too large (over 40 MB)")
    if data[:4] == b"%PDF" or "pdf" in r.headers.get("content-type", ""):
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return [(i + 1, page.extract_text() or "") for i, page in enumerate(reader.pages)]
    html = data.decode(r.encoding or "utf-8", errors="ignore")
    html = re.sub(r"(?is)<(script|style|nav|footer|header).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    return [(1, re.sub(r"[ \t]+", " ", text))]


def _chunk(pages: list[tuple[int, str]]) -> list[dict]:
    chunks = []
    for page, text in pages:
        text = re.sub(r"\s*\n\s*", "\n", text).strip()
        start = 0
        while start < len(text):
            piece = text[start:start + CHUNK_CHARS].strip()
            if len(piece) > 80:  # skip near-empty pages and page numbers
                chunks.append({"page": page, "text": piece})
            start += CHUNK_CHARS - OVERLAP
    return chunks


async def _embed(texts: list[str]) -> list[list[float]]:
    out = []
    for i in range(0, len(texts), EMBED_BATCH):
        r = await litellm.aembedding(model=config.EMBED_MODEL, input=texts[i:i + EMBED_BATCH],
                                     vertex_location=config.EMBED_LOCATION, num_retries=4)
        out.extend(d["embedding"] for d in r.data)
    return out


async def ingest(device_id: str, url: str) -> dict:
    pages = await _fetch_pages(url)
    chunks = _chunk(pages)
    if not chunks:
        raise ValueError("no readable text in that manual (it may be scanned images)")
    vectors = await _embed([c["text"] for c in chunks])
    for c, v in zip(chunks, vectors):
        c["vec"] = [round(x, 5) for x in v]
    store.write_json(_key(device_id), {"device_id": device_id, "url": url, "chunks": chunks})
    return {"device_id": device_id, "url": url, "pages": len(pages), "chunks": len(chunks)}


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


async def search(device_id: str, query: str, k: int = 4) -> list[dict]:
    manual = store.read_json(_key(device_id), None)
    if not manual:
        return []
    [qv] = await _embed([query])
    scored = sorted(manual["chunks"], key=lambda c: _cosine(qv, c["vec"]), reverse=True)[:k]
    return [{"page": c["page"], "score": round(_cosine(qv, c["vec"]), 3), "text": c["text"]} for c in scored]


def pages(device_id: str) -> dict | None:
    """The stored manual put back together page by page (the chunk overlaps removed), for reading."""
    manual = store.read_json(_key(device_id), None)
    if not manual:
        return None
    by_page: dict[int, str] = {}
    for c in manual["chunks"]:
        text = c["text"]
        by_page[c["page"]] = by_page[c["page"]] + text[OVERLAP:] if c["page"] in by_page else text
    return {"url": manual.get("url", ""), "pages": [{"page": k, "text": v} for k, v in sorted(by_page.items())]}
