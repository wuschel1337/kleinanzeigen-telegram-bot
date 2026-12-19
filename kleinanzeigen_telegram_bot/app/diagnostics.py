"""Startup self-check: writes one compact block about the environment into the add-on log.

No secrets are logged (tokens/passwords only as "gesetzt"/"leer").
"""
from __future__ import annotations

import base64
import logging
import os
import re
import socket
import subprocess
import time

log = logging.getLogger("selbsttest")


def _run(cmd: list[str], timeout: int = 10) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else "-"
    except Exception as e:  # noqa: BLE001
        return f"nicht ermittelbar ({type(e).__name__})"


def _kab_version() -> str:
    """kleinanzeigen-bot prints an ASCII logo first; pick the "Version: …" line."""
    try:
        out = subprocess.run(["/opt/kleinanzeigen-bot", "--version"], capture_output=True, text=True, timeout=15)
        m = re.search(r"Version:\s*(\S+)", (out.stdout or "") + (out.stderr or ""))
        return m.group(1) if m else _run(["/opt/kleinanzeigen-bot", "--version"])
    except Exception as e:  # noqa: BLE001
        return f"nicht ermittelbar ({type(e).__name__})"


def _cpu() -> str:
    try:
        flags = next(l for l in open("/proc/cpuinfo") if l.startswith("flags")).split()
    except (OSError, StopIteration):
        return "unbekannt"
    v2 = all(f in flags for f in ("sse4_2", "popcnt", "ssse3"))
    return f"{os.cpu_count()} Kerne, x86-64-v2: {'ja' if v2 else 'NEIN'}, AVX2: {'ja' if 'avx2' in flags else 'nein'}"


def _ram() -> str:
    try:
        info = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
        return f"{info['MemAvailable'] // 1024} MB frei von {info['MemTotal'] // 1024} MB"
    except (OSError, KeyError, ValueError):
        return "unbekannt"


def _rembg() -> str:
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        return "Module ok"
    except Exception as e:  # noqa: BLE001
        return f"NICHT nutzbar: {str(e).strip().splitlines()[-1] if str(e).strip() else type(e).__name__}"


def desktop_check(port: int = 6081, user: str = "user", password: str = "") -> str:
    """Open the desktop's WebSocket directly (like the browser does) and report what happens."""
    key = base64.b64encode(os.urandom(16)).decode()
    auth = base64.b64encode(f"{user}:{password}".encode()).decode()
    req = (f"GET /websockify HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
           f"Connection: Upgrade\r\nOrigin: http://127.0.0.1\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
           f"Sec-WebSocket-Protocol: binary\r\nAuthorization: Basic {auth}\r\n\r\n")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(req.encode())
            data, t0 = b"", time.time()
            while b"\r\n\r\n" not in data and time.time() - t0 < 5:
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
            status = data.split(b"\r\n", 1)[0].decode("latin-1") or "keine Antwort"
            if " 101 " not in status:
                return f"Handshake abgelehnt: {status}"
            rest = data.split(b"\r\n\r\n", 1)[1]
            s.settimeout(3)
            try:
                while len(rest) < 14:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    rest += chunk
            except socket.timeout:
                pass
            if not rest:
                return "Handshake ok (101), aber der Server sendet nichts / schließt sofort"
            return f"ok (101), erste Daten: {rest[2:16]!r}"
    except OSError as e:
        return f"nicht erreichbar: {e}"


def collect(settings, version: str) -> list[str]:
    s = settings
    return [
        f"Add-on {version}",
        f"CPU: {_cpu()} | RAM: {_ram()}",
        f"kleinanzeigen-bot: {_kab_version()}",
        f"Chromium: {_run(['chromium', '--version'])}",
        f"Freistellen: {_rembg()} (Hintergrund: {s.background})",
        f"DISPLAY: {os.environ.get('DISPLAY', '-')}",
        f"Desktop-Verbindung: {desktop_check(password=os.environ.get('VNC_PW', ''))}",
        f"Optionen: Modell {s.claude_model}, Versand {s.default_shipping}, Preisart {s.default_price_type}, "
        f"Preisrecherche {'an' if s.price_research else 'aus'}, Telegram-IDs {len(s.allowed_user_ids)}, "
        f"Bot-Token {'gesetzt' if s.telegram_bot_token else 'LEER'}, API-Schlüssel "
        f"{'gesetzt' if s.anthropic_api_key else 'LEER'}, Kleinanzeigen-Login "
        f"{'gesetzt' if s.can_publish else 'leer'}",
    ]


def run(settings, version: str) -> None:
    for line in collect(settings, version):
        log.info(line)
