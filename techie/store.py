"""A tiny key/value file store: a local folder, or a Cloud Storage bucket on Cloud Run.

Keys look like paths ("users/grandma/profile.json"). Every key is built from slugs this app
makes, never from raw user text, so nothing can escape the folder.
"""

import json
import os
import re

from . import config


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:80] or "unknown"


class _Local:
    def __init__(self, root: str):
        self.root = root

    def _path(self, key: str) -> str:
        return os.path.join(self.root, *key.split("/"))

    def read(self, key: str) -> str | None:
        try:
            with open(self._path(key), encoding="utf-8") as f:
                return f.read()
        except FileNotFoundError:
            return None

    def write(self, key: str, text: str) -> None:
        p = self._path(key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)

    def list(self, prefix: str) -> list[str]:
        base = self._path(prefix)
        if not os.path.isdir(base):
            return []
        return sorted(prefix.rstrip("/") + "/" + n for n in os.listdir(base))


class _Bucket:
    def __init__(self, name: str):
        from google.cloud import storage

        self.bucket = storage.Client().bucket(name)

    def read(self, key: str) -> str | None:
        blob = self.bucket.blob(key)
        return blob.download_as_text() if blob.exists() else None

    def write(self, key: str, text: str) -> None:
        self.bucket.blob(key).upload_from_string(text, content_type="text/plain; charset=utf-8")

    def list(self, prefix: str) -> list[str]:
        return sorted(b.name for b in self.bucket.list_blobs(prefix=prefix.rstrip("/") + "/"))


_backend = _Bucket(config.BUCKET) if config.BUCKET else _Local(config.DATA_DIR)


def read_text(key: str) -> str | None:
    return _backend.read(key)


def write_text(key: str, text: str) -> None:
    _backend.write(key, text)


def read_json(key: str, default):
    raw = _backend.read(key)
    return json.loads(raw) if raw else default


def write_json(key: str, obj) -> None:
    _backend.write(key, json.dumps(obj, indent=1))


def list_keys(prefix: str) -> list[str]:
    return _backend.list(prefix)
