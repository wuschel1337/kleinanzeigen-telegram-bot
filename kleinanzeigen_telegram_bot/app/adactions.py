"""Extend / reserve / re-activate published ads via kleinanzeigen-bot (used by /anzeigen)."""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time

from publisher import AFTER_SUCCESS_GRACE, KAB_DIR, LOG_DIR, _cmd, _credentials_env, _lock, write_config
from settings import Settings

log = logging.getLogger(__name__)

AD_COMMANDS = {
    "extend": ("ERFOLG: Anzeige mit ID", "verlängert"),
    "reserve": ("ist jetzt reserviert", "reserviert"),
    "activate": ("ist jetzt aktiv", "wieder aktiviert"),
}


def ad_command(s: Settings, cmd: str, ad_id: str) -> dict:
    """Run extend / reserve / activate for one ad. Returns {"ok", "reason"}."""
    marker, done = AD_COMMANDS[cmd]
    with _lock:
        write_config(s)
        log.info("kleinanzeigen-bot %s für Anzeige %s", cmd, ad_id)
        proc = subprocess.Popen(
            _cmd(cmd, f"--ads={ad_id}"), cwd=KAB_DIR, env=_credentials_env(s), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1, start_new_session=True,
        )

        def _stop() -> None:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, 9)
                except OSError:
                    proc.kill()

        timer = threading.Timer(10 * 60, _stop)
        timer.start()
        lines: list[str] = []
        ok = False
        grace: threading.Timer | None = None
        for line in proc.stdout:
            lines.append(line)
            log.info("%s: %s", cmd, line.rstrip())
            if marker in line and not ok:
                ok = True
                grace = threading.Timer(AFTER_SUCCESS_GRACE, _stop)
                grace.start()
        rc = proc.wait()
        timer.cancel()
        if grace:
            grace.cancel()
    output = "".join(lines)
    (LOG_DIR / f"{cmd}-{ad_id}-{int(time.time())}.log").write_text(output, encoding="utf-8")
    if ok:
        return {"ok": True, "reason": f"Anzeige {done}."}
    m = re.search(r"läuft in (\d+) Tagen ab \(Verlängern nur innerhalb von 8 Tagen", output)
    if m:
        reason = f"Verlängern geht erst 8 Tage vor Ablauf – die Anzeige läuft noch {m.group(1)} Tage."
    elif "Keine Anzeigen" in output or "nicht aktiv" in output:
        reason = "Kleinanzeigen kennt die Anzeige in diesem Zustand nicht (gelöscht oder schon umgestellt?)."
    elif "captcha" in output.lower():
        reason = "Kleinanzeigen hat ein Captcha verlangt → /login und im „Kleinanzeigen-Browser“ lösen."
    else:
        reason = f"kleinanzeigen-bot meldet einen Fehler (Code {rc}) → Details im Add-on-Log unter „{cmd}:“."
    return {"ok": False, "reason": reason}
