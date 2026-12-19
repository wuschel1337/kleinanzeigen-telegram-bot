"""Remembers which categories Kleinanzeigen wants refined (e.g. 'nintendo' -> console model).

Next time an ad lands in such a category the sub-selection is chosen before the first publish run,
so the extra browser run ("category needs a further selection") is skipped.
"""
from __future__ import annotations

import json
import logging
import threading

from settings import DATA_DIR

log = logging.getLogger(__name__)
FILE = DATA_DIR / "subcategories.json"
_lock = threading.Lock()


def _load() -> dict[str, list[str]]:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def options_for(category: str) -> tuple[str, list[str]]:
    """(parent path, options) if this category is known to need a sub-selection, else ("", [])."""
    category = (category or "").strip().strip("/")
    opts = _load().get(category)
    return (category, opts) if opts else ("", [])


def remember(parent: str, options: list[str]) -> None:
    parent = parent.strip().strip("/")
    if not parent or not options:
        return
    with _lock:
        data = _load()
        if data.get(parent) == options:
            return
        data[parent] = options
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(FILE)
        log.info("Unterauswahl gemerkt: %s (%d Werte)", parent, len(options))
