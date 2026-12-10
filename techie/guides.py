"""The guide library: filesystem RAG over instructions the web agent found and wrote down.

Each guide is a markdown file at guides/<device_id>/<topic>.md. The web agent lists the folder,
reads a guide that fits, and only searches the web when none does. Then it saves what it found,
so the next person with the same device and problem gets it without a search.
"""

from datetime import date

from . import store

GENERAL = "general"  # guides that are not tied to one device, e.g. a WhatsApp feature


def list_guides(device_id: str) -> list[dict]:
    out = []
    for folder in {store.slug(device_id), GENERAL}:
        for key in store.list_keys(f"guides/{folder}"):
            if key.endswith(".md"):
                text = store.read_text(key) or ""
                title = text.splitlines()[0].lstrip("# ").strip() if text else key
                out.append({"name": key.removeprefix("guides/"), "title": title})
    return out


def read_guide(name: str) -> str | None:
    folder, _, file = name.partition("/")
    if not file:
        return None
    return store.read_text(f"guides/{store.slug(folder)}/{store.slug(file.removesuffix('.md'))}.md")


def save_guide(device_id: str, topic: str, steps: list[str], sources: list[str]) -> str:
    folder = store.slug(device_id) if device_id else GENERAL
    name = f"{folder}/{store.slug(topic)}.md"
    body = [f"# {topic}", "", f"Device: {device_id or 'any'}  ", f"Saved: {date.today().isoformat()}", "",
            "## Steps", ""]
    body += [f"{i}. {s}" for i, s in enumerate(steps, 1)]
    body += ["", "## Sources", ""] + [f"- {u}" for u in sources]
    store.write_text(f"guides/{name}", "\n".join(body) + "\n")
    return name
