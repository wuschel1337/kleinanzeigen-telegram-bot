"""Hands approved drafts to kleinanzeigen-bot (https://github.com/Second-Hand-Friends/kleinanzeigen-bot)."""
from __future__ import annotations

import logging
import os
import pty
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import yaml

from drafts import Draft
from settings import KAB_BINARY, KAB_DIR, Settings

log = logging.getLogger(__name__)

CONFIG_FILE = KAB_DIR / "config.yaml"
ADS_DIR = KAB_DIR / "ads"
LOG_DIR = KAB_DIR / "logs"
PUBLISH_TIMEOUT = 15 * 60

SHIPPING_OPTIONS = {
    "S": ["DHL_2", "Hermes_Päckchen"],
    "M": ["DHL_5", "Hermes_M"],
    "L": ["DHL_10", "Hermes_L"],
}

# "Kleinanzeigen verlangt unter '161/227/nintendo' eine weitere Auswahl. Hänge einen dieser Werte an den
#  Kategoriepfad an: nintendo_switch_2, nintendo_switch_1, wii_u, ..."
_FORM_RE = re.compile(r"Validierung des Anzeigenformulars fehlgeschlagen: (.+?)\.(?:\.|\s|$)")
_SUCCESS_RE = re.compile(r"(?:ERFOLG: Anzeige mit ID|SUCCESS: ad published with ID) (\d+)")
AFTER_SUCCESS_GRACE = 30  # kleinanzeigen-bot sometimes keeps running after the ad is online
_SUBCAT_RE = re.compile(r"verlangt unter '([^']+)' eine weitere Auswahl\..*?an den Kategoriepfad an: ([\w ,\-]+)")

_lock = threading.Lock()
_login_proc: subprocess.Popen | None = None
_login_tty: int | None = None   # master side of the pseudo terminal of the login process


def _env() -> dict:
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":99")
    return env


def write_config(s: Settings) -> None:
    KAB_DIR.mkdir(parents=True, exist_ok=True)
    ADS_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    cfg = {
        "login": {
            "username": "${KLEINANZEIGEN_BOT_USERNAME}",
            "password": "${KLEINANZEIGEN_BOT_PASSWORD}",
        },
        "ad_files": ["./ads/**/ad_*.yaml"],
        "ad_defaults": {
            "active": True,
            "type": "OFFER",
            "price_type": "NEGOTIABLE",
            "shipping_type": "PICKUP",
            "contact": {
                "name": s.contact_name or "",
                "street": s.contact_street or "",
                "zipcode": s.contact_zipcode or "",
                "phone": s.contact_phone or "",
            },
            # we never call "publish --ads=due", so nothing is republished automatically
            "republication_interval": 30,
        },
        "browser": {
            "arguments": ["--disable-dev-shm-usage"],
            "use_private_window": False,
            "user_data_dir": str(KAB_DIR / "browser-profile"),  # keeps the login session
        },
        # captcha: abort instead of waiting forever; the bot then sends the package as fallback
        "captcha": {"auto_restart": True, "restart_delay": "1h"},
        # never pick a paid package; only relevant in flows with a package selection step
        "publishing": {"package_selection": "BASIS"},
        "update_check": {"enabled": False},
    }
    CONFIG_FILE.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _credentials_env(s: Settings) -> dict:
    env = _env()
    env["KLEINANZEIGEN_BOT_USERNAME"] = s.kleinanzeigen_username
    env["KLEINANZEIGEN_BOT_PASSWORD"] = s.kleinanzeigen_password
    return env


def _cmd(*args: str) -> list[str]:
    return [KAB_BINARY, "--workspace-mode=portable", f"--config={CONFIG_FILE}", *args]


def ad_yaml(d: Draft) -> dict:
    ai = d.ai
    ad = {
        "active": True,
        "type": "OFFER",
        "title": ai.get("title", ""),
        "description": ai.get("description", ""),
        "price": int(d.price),
        "price_type": d.price_type,
        "shipping_type": d.shipping_type,
        "images": ["images/*.jpg"],
        "special_attributes": {"condition_s": ai.get("condition", "ok")},
    }
    if d.category_path:
        ad["category"] = d.category_path
    elif ai.get("category"):
        ad["category"] = ai["category"]
    if d.shipping_type == "SHIPPING":
        ad["shipping_options"] = d.shipping_options
    return ad


def _write_ad(d: Draft) -> Path:
    ad_dir = ADS_DIR / d.id
    img_dir = ad_dir / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    for old in img_dir.glob("*.jpg"):
        old.unlink()
    for i, name in enumerate(d.images, start=1):
        shutil.copy2(d.path(name), img_dir / f"{i:02d}.jpg")
    ad_file = ad_dir / f"ad_{d.id}.yaml"
    ad_file.write_text(yaml.safe_dump(ad_yaml(d), allow_unicode=True, sort_keys=False), encoding="utf-8")
    return ad_file


def _deactivate(ad_file: Path) -> None:
    """Failed ads must not be picked up again by a later 'publish --ads=new'."""
    try:
        data = yaml.safe_load(ad_file.read_text(encoding="utf-8")) or {}
        data["active"] = False
        ad_file.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        log.exception("Konnte %s nicht deaktivieren", ad_file)


def publish(s: Settings, d: Draft) -> dict:
    """Publish one draft. Returns {"ok", "ad_id", "url", "reason", "log_tail"}."""
    with _lock:
        old = ADS_DIR / d.id / f"ad_{d.id}.yaml"
        if old.exists():  # already online (e.g. bot restarted before the reply) -> never publish twice
            prev = str((yaml.safe_load(old.read_text(encoding="utf-8")) or {}).get("id") or "")
            if prev:
                log.info("Entwurf %s ist bereits online (ID %s) – nicht erneut veröffentlicht", d.id, prev)
                return {"ok": True, "ad_id": prev, "url": f"https://www.kleinanzeigen.de/s-anzeige/{prev}",
                        "reason": "", "log_tail": ""}
        write_config(s)
        ad_file = _write_ad(d)
        log_file = LOG_DIR / f"publish-{d.id}-{int(time.time())}.log"
        log.info("Veröffentliche Entwurf %s …", d.id)
        proc = subprocess.Popen(
            _cmd("publish", "--ads=new"), cwd=KAB_DIR, env=_credentials_env(s), stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            start_new_session=True,  # own process group -> browser children can be stopped together
        )

        def _stop(why: str) -> None:
            if proc.poll() is None:
                log.info("Beende kleinanzeigen-bot (%s)", why)
                try:
                    os.killpg(proc.pid, 9)
                except OSError:
                    proc.kill()

        timer = threading.Timer(PUBLISH_TIMEOUT, _stop, args=("Zeitüberschreitung",))
        timer.start()
        grace: threading.Timer | None = None
        seen_id = ""
        lines: list[str] = []
        for line in proc.stdout:  # live in the add-on log, so problems are visible while it runs
            lines.append(line)
            log.info("publish: %s", line.rstrip())
            m = _SUCCESS_RE.search(line)
            if m and not seen_id:
                seen_id = m.group(1)
                grace = threading.Timer(AFTER_SUCCESS_GRACE, _stop, args=("Anzeige ist online, Nachlauf beendet",))
                grace.start()
        rc = proc.wait()
        timed_out = not timer.is_alive() and not seen_id
        timer.cancel()
        if grace:
            grace.cancel()
        output = "".join(lines)
        if timed_out:
            rc = -1
            output += "\n[Zeitüberschreitung beim Veröffentlichen]"
        log_file.write_text(output, encoding="utf-8")
        log.info("kleinanzeigen-bot publish beendet (rc=%s), Log: %s", rc, log_file)

        data = yaml.safe_load(ad_file.read_text(encoding="utf-8")) or {}
        ad_id = str(data.get("id") or "")
        if not ad_id and seen_id:
            ad_id = seen_id
            _deactivate(ad_file)  # never publish the same ad twice
        tail = "\n".join(output.strip().splitlines()[-15:])
        if ad_id:
            return {"ok": True, "ad_id": ad_id, "url": f"https://www.kleinanzeigen.de/s-anzeige/{ad_id}",
                    "reason": "", "log_tail": tail}

        _deactivate(ad_file)
        m = _SUBCAT_RE.search(output)
        if m:
            options = [o.strip() for o in m.group(2).split(",") if o.strip()]
            return {"ok": False, "ad_id": "", "url": "", "log_tail": tail,
                    "reason": "Kleinanzeigen verlangt eine genauere Kategorie.",
                    "needs_subcategory": {"path": m.group(1), "options": options}}
        low = output.lower()
        form = _FORM_RE.search(output)
        if form:
            msg = form.group(1).strip()
            hint = ""
            if "postleitzahl" in msg.lower():
                hint = " → Add-on → Konfiguration → Postleitzahl (5-stellig) korrigieren und Add-on neu starten."
            return {"ok": False, "ad_id": "", "url": "", "log_tail": tail,
                    "reason": f"Kleinanzeigen hat das Formular abgelehnt: „{msg}“{hint}"}
        if "captcha" in low:
            reason = "Kleinanzeigen hat ein Captcha verlangt → /login und im „Kleinanzeigen-Browser“ lösen."
        elif any(w in low for w in ("sms", "verifizier", "verification", "bestätig")):
            reason = "Kleinanzeigen will das Gerät bestätigen (SMS) → /login und im „Kleinanzeigen-Browser“ bestätigen."
        elif "login" in low and any(w in low for w in ("fail", "fehl", "falsch", "invalid", "incorrect")):
            reason = ("Anmeldung fehlgeschlagen → Kleinanzeigen-E-Mail/Passwort in der Add-on-Konfiguration "
                      "prüfen, danach /login.")
        elif rc == -1:
            reason = "Zeitüberschreitung beim Veröffentlichen (Kleinanzeigen langsam oder hängt) → später erneut ✅."
        else:
            reason = f"kleinanzeigen-bot meldet einen Fehler (Code {rc}) → Details im Add-on-Log unter „publish:“."
        return {"ok": False, "ad_id": "", "url": "", "reason": reason, "log_tail": tail}


def start_login(s: Settings) -> None:
    """Open a visible browser on the add-on desktop for a manual login (captcha, SMS check)."""
    global _login_proc, _login_tty
    with _lock:
        if _login_proc and _login_proc.poll() is None:
            return
        write_config(s)
        log.info("Starte manuelle Anmeldung (kleinanzeigen-bot login)")
        # "login" insists on an interactive terminal -> give it a pseudo terminal
        master, slave = pty.openpty()
        env = _credentials_env(s)
        env.setdefault("TERM", "dumb")
        _login_proc = subprocess.Popen(
            _cmd("login"), cwd=KAB_DIR, env=env, stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True,
        )
        os.close(slave)
        _login_tty = master
        threading.Thread(target=_mirror_output, args=(_login_proc, master, LOG_DIR / "login.log"),
                         daemon=True).start()


def _mirror_output(proc: subprocess.Popen, master: int, path: Path) -> None:
    """Copy the login output into the add-on log (visible in HA) and into a file."""
    buf = b""
    with open(path, "w", encoding="utf-8") as fh:
        while True:
            try:
                chunk = os.read(master, 4096)
            except OSError:  # child closed the terminal
                break
            if not chunk:
                break
            buf += chunk
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                line = raw.decode("utf-8", "replace").rstrip("\r")
                fh.write(line + "\n")
                fh.flush()
                log.info("login: %s", line)
    log.info("Manuelle Anmeldung beendet (Code %s)", proc.wait())


def login_status() -> tuple[bool, str]:
    """(still running, last lines of the login output)."""
    running = bool(_login_proc and _login_proc.poll() is None)
    try:
        tail = "\n".join((LOG_DIR / "login.log").read_text(encoding="utf-8").strip().splitlines()[-6:])
    except OSError:
        tail = ""
    return running, tail


def finish_login() -> str:
    """Confirm the manual login (sends Enter to the bot) and wait for it to end."""
    global _login_proc, _login_tty
    proc = _login_proc
    if not proc:
        return "Es läuft keine Anmeldung."
    try:
        if proc.poll() is None and _login_tty is not None:
            os.write(_login_tty, b"\n")
        proc.wait(timeout=90)
    except (subprocess.TimeoutExpired, BrokenPipeError, OSError):
        proc.terminate()
    finally:
        _login_proc = None
        if _login_tty is not None:
            try:
                os.close(_login_tty)
            except OSError:
                pass
            _login_tty = None
    tail = ""
    try:
        tail = "\n".join((LOG_DIR / "login.log").read_text(encoding="utf-8").strip().splitlines()[-5:])
    except OSError:
        pass
    return tail
