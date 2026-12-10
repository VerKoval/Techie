"""The guide library: filesystem RAG over instructions the web agent found and wrote down.

Each guide is a markdown file at guides/<device_id>/<topic>.md. The web agent lists the folder,
reads a guide that fits, and only searches the web when none does. Then it saves what it found,
so the next person with the same device and problem gets it without a search.
"""

from datetime import date
from pathlib import Path

from . import store

GENERAL = "general"  # guides that are not tied to one device, e.g. a WhatsApp feature

# Guides her family wrote and checked by hand on the real phone. They ship with the code, come
# first, and are never overwritten by the web agent.
CHECKED = Path(__file__).parent / "checked_guides"


def _checked_folder(device_id: str) -> Path | None:
    slug = store.slug(device_id or "")
    for name in (slug, slug.replace("galaxy-", ""), slug.replace("samsung-", "samsung-galaxy-")):
        if name and (CHECKED / name).is_dir():
            return CHECKED / name
    # e.g. "samsung-galaxy-s24-android-14": every word of the folder name is in it
    words = set(slug.split("-"))
    for folder in CHECKED.iterdir() if CHECKED.is_dir() else []:
        if folder.is_dir() and set(folder.name.split("-")) <= words:
            return folder
    return None


def checked_guides(device_id: str) -> list[dict]:
    folder = _checked_folder(device_id)
    if not folder:
        return []
    out = []
    for f in sorted(folder.glob("*.md")):
        text = f.read_text(encoding="utf-8")
        out.append({"name": f"{folder.name}/{f.name}", "title": "CHECKED BY FAMILY: " + text.splitlines()[0].lstrip("# ").strip(),
                    "text": text})
    return out


def list_guides(device_id: str) -> list[dict]:
    """Guides the web agent saved. The family's checked guides are the Manual agent's job."""
    out = []
    taken = {g["name"] for g in checked_guides(device_id)}
    for folder in {store.slug(device_id), GENERAL}:
        for key in store.list_keys(f"guides/{folder}"):
            if key.endswith(".md") and key.removeprefix("guides/") not in taken:
                text = store.read_text(key) or ""
                title = text.splitlines()[0].lstrip("# ").strip() if text else key
                out.append({"name": key.removeprefix("guides/"), "title": title})
    return out


def read_guide(name: str) -> str | None:
    folder, _, file = name.partition("/")
    if not file:
        return None
    checked = CHECKED / folder / file
    if checked.is_file() and checked.resolve().is_relative_to(CHECKED.resolve()):
        return checked.read_text(encoding="utf-8")
    return store.read_text(f"guides/{store.slug(folder)}/{store.slug(file.removesuffix('.md'))}.md")


def save_guide(device_id: str, topic: str, steps: list[str], sources: list[str]) -> str:
    folder = store.slug(device_id) if device_id else GENERAL
    name = f"{folder}/{store.slug(topic)}.md"
    if any(g["name"].split("/")[-1] == name.split("/")[-1] for g in checked_guides(device_id)):
        return f"{name} not saved: a guide checked by family already covers this, use that one"
    body = [f"# {topic}", "", f"Device: {device_id or 'any'}  ", f"Saved: {date.today().isoformat()}", "",
            "## Steps", ""]
    body += [f"{i}. {s}" for i, s in enumerate(steps, 1)]
    body += ["", "## Sources", ""] + [f"- {u}" for u in sources]
    store.write_text(f"guides/{name}", "\n".join(body) + "\n")
    return name
