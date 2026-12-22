"""Daily function test: do the services this bot depends on still answer the way it expects?

Checks Telegram, Claude and the Kleinanzeigen search with small real requests and publishes the
result as an MQTT sensor in Home Assistant. It never logs in to Kleinanzeigen and never publishes an ad.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

import requests

import ai
import diagnostics
import pricing

log = logging.getLogger("funktionstest")

BASE = "kleinanzeigen_telegram_bot/selbsttest"
FIRST_AFTER = 90              # seconds after the start
EVERY = 24 * 3600
AGAIN_AFTER_ERROR = 3600
SEARCH = "fahrrad"            # always has plenty of offers
MIN_OFFERS = 5


def _check_claude(s) -> str:
    ai.ping(s.anthropic_api_key, s.claude_model)
    return ""


def _check_search() -> str:
    r = pricing.research(SEARCH)
    if not r["ok"]:
        return r["error"] or "keine Antwort"
    if len(r["prices"]) < MIN_OFFERS:
        return f"nur {len(r['prices'])} Angebote erkannt – Seite geändert?"
    return ""


def _check_publisher() -> str:
    version = diagnostics._kab_version()
    return f"kleinanzeigen-bot startet nicht: {version}" if version.startswith("nicht ermittelbar") else ""


async def run(s, get_me: Callable[[], Awaitable], explain: Callable[[Exception], str]) -> dict[str, str]:
    """Return {part: problem}; an empty text means ok."""
    async def telegram() -> str:
        await get_me()
        return ""

    parts: dict[str, Callable[[], Awaitable[str]]] = {
        "Telegram": telegram,
        "Claude": lambda: asyncio.to_thread(_check_claude, s),
    }
    if s.price_research:
        parts["Preissuche"] = lambda: asyncio.to_thread(_check_search)
    if s.can_publish:
        parts["Veröffentlichen"] = lambda: asyncio.to_thread(_check_publisher)
    result = {}
    for name, check in parts.items():
        try:
            result[name] = await check()
        except Exception as e:  # noqa: BLE001
            result[name] = explain(e)
    return result


def report(result: dict[str, str]) -> None:
    """Publish via Home Assistant's own MQTT integration, so no broker access is needed here."""
    bad = {k: v for k, v in result.items() if v}
    text = "; ".join(f"{k}: {v}" for k, v in bad.items())
    if bad:
        log.warning("Funktionstest: %s", text)
    else:
        log.info("Funktionstest ok (%s)", ", ".join(result))
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return
    config = {
        "name": "Selbsttest",
        "unique_id": "kleinanzeigen_telegram_bot_selbsttest",
        "default_entity_id": "sensor.kleinanzeigen_telegram_bot_selbsttest",
        "icon": "mdi:shield-check",
        "entity_category": "diagnostic",
        "state_topic": f"{BASE}/state",
        "json_attributes_topic": f"{BASE}/attr",
        "device": {"identifiers": ["kleinanzeigen_telegram_bot"], "name": "Kleinanzeigen Telegram Bot",
                   "manufacturer": "wuschel1337", "model": "Add-on"},
    }
    attr = {"zeitpunkt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "fehler": text[:250] or None, "geprueft": list(result)}
    try:
        for topic, payload in (
            ("homeassistant/sensor/kleinanzeigen_telegram_bot/selbsttest/config", json.dumps(config, ensure_ascii=False)),
            (f"{BASE}/attr", json.dumps(attr, ensure_ascii=False)),
            (f"{BASE}/state", "fehler" if bad else "ok"),
        ):
            requests.post("http://supervisor/core/api/services/mqtt/publish", timeout=10,
                          headers={"Authorization": f"Bearer {token}"},
                          json={"topic": topic, "payload": payload, "retain": True, "qos": 1}).raise_for_status()
    except requests.RequestException as e:
        log.warning("Ergebnis nicht an Home Assistant übergeben (MQTT eingerichtet?): %s", e)


def _listen(loop: asyncio.AbstractEventLoop, wake: asyncio.Event) -> None:
    """Home Assistant can start the test by writing "selbsttest" to the add-on (hassio.app_stdin)."""
    for line in sys.stdin:
        if "selbsttest" in line:
            loop.call_soon_threadsafe(wake.set)


async def loop(s, get_me, explain) -> None:
    wake = asyncio.Event()
    threading.Thread(target=_listen, args=(asyncio.get_running_loop(), wake), daemon=True).start()
    delay = FIRST_AFTER
    while True:
        try:
            await asyncio.wait_for(wake.wait(), delay)
        except asyncio.TimeoutError:
            pass
        wake.clear()
        delay = AGAIN_AFTER_ERROR
        try:
            result = await run(s, get_me, explain)
            await asyncio.to_thread(report, result)
            if not any(result.values()):
                delay = EVERY
        except Exception:  # noqa: BLE001
            log.exception("Funktionstest abgebrochen")
