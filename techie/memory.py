"""Memory across sessions: her devices, who to call, what confuses her, and past problems.

Device ids are slugs of brand + model, so the manual and saved guides for a model are shared
by everyone who owns it.
"""

from datetime import datetime, timezone

from . import store

MAX_HISTORY = 20


def _key(user: str) -> str:
    return f"users/{store.slug(user)}/profile.json"


def profile(user: str) -> dict:
    p = store.read_json(_key(user), {})
    p.setdefault("user", user)
    p.setdefault("family", {"name": "your family", "phone": ""})
    p.setdefault("devices", [])
    p.setdefault("notes", [])
    p.setdefault("history", [])
    return p


def _save(p: dict) -> None:
    store.write_json(_key(p["user"]), p)


def add_device(user: str, name: str, kind: str, brand: str, model: str, os: str = "") -> dict:
    p = profile(user)
    brand, model = brand.strip(), model.strip()
    if model.lower().startswith(brand.lower() + " "):  # "Samsung" + "Samsung NU7100" -> "NU7100"
        model = model[len(brand) + 1:].strip()
    device_id = store.slug(f"{brand} {model}")
    old = next((d for d in p["devices"] if d["id"] == device_id), {})
    device = {"id": device_id, "name": name, "kind": kind.lower(), "brand": brand, "model": model,
              "os": os or old.get("os", "")}  # e.g. "Android 7.1 (Samsung TouchWiz)", "iOS 16"
    p["devices"] = [d for d in p["devices"] if d["id"] != device["id"]] + [device]
    _save(p)
    return device


def remove_device(user: str, device_id: str) -> list[dict]:
    p = profile(user)
    p["devices"] = [d for d in p["devices"] if d["id"] != device_id]
    _save(p)
    return p["devices"]


def set_family(user: str, name: str, phone: str = "") -> dict:
    p = profile(user)
    p["family"] = {"name": name, "phone": phone}
    _save(p)
    return p["family"]


def add_note(user: str, note: str) -> None:
    p = profile(user)
    if note not in p["notes"]:
        p["notes"] = (p["notes"] + [note])[-15:]
        _save(p)


def add_history(user: str, entry: dict) -> None:
    p = profile(user)
    entry = {"when": datetime.now(timezone.utc).isoformat(timespec="minutes"), **entry}
    p["history"] = (p["history"] + [entry])[-MAX_HISTORY:]
    _save(p)


def device(user: str, device_id: str) -> dict | None:
    return next((d for d in profile(user)["devices"] if d["id"] == device_id), None)


def describe(d: dict | None) -> str:
    """'Samsung Galaxy J2, running Android 7.1 (Samsung TouchWiz)': what every agent is told."""
    if not d:
        return ""
    return f"{d['brand']} {d['model']}" + (f", running {d['os']}" if d.get("os") else "")
