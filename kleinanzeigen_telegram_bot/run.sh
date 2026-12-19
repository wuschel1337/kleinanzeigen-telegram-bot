#!/usr/bin/env bash
# Start script of the add-on: browser desktop (for manual login / captcha) + Telegram bot
set -euo pipefail

DATA=/data
KAB="$DATA/kab"
mkdir -p "$KAB" "$DATA/drafts"

export HOME=/root
export LANG=de_DE.UTF-8
export TZ="${TZ:-Europe/Berlin}"

# --- Browser desktop (KasmVNC + Openbox), reachable only through Home Assistant ingress ---
# No password prompt for the user: Home Assistant authenticates ingress users, and ingress_guard.py
# only lets the ingress proxy through and adds the desktop credentials itself
# (a basic-auth prompt does not show inside the HA app).
VNC_DISPLAY=:99
PW_FILE="$KAB/.vnc-password"
if [ ! -s "$PW_FILE" ]; then
  (umask 077 && head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 20 > "$PW_FILE")
fi
VNC_PW="$(cat "$PW_FILE")"
printf '%s\n%s\n' "$VNC_PW" "$VNC_PW" | kasmvncpasswd -u user -w -o >/dev/null

mkdir -p /tmp/.X11-unix
rm -f "/tmp/.X${VNC_DISPLAY#:}-lock" "/tmp/.X11-unix/X${VNC_DISPLAY#:}"
Xvnc "$VNC_DISPLAY" -geometry 1280x900 -depth 24 \
  -websocketPort 6081 -interface 127.0.0.1 -PublicIP 127.0.0.1 \
  -SecurityTypes None -sslOnly 0 \
  -httpd /usr/share/kasmvnc/www >/tmp/xvnc.log 2>&1 &

for _ in $(seq 100); do
  [ -S "/tmp/.X11-unix/X${VNC_DISPLAY#:}" ] && break
  sleep 0.1
done
if [ -S "/tmp/.X11-unix/X${VNC_DISPLAY#:}" ]; then
  export DISPLAY=$VNC_DISPLAY
  openbox >/tmp/openbox.log 2>&1 &
  echo "[run] Browser-Desktop läuft (Seitenleiste: Kleinanzeigen-Browser, Anmeldung über Home Assistant)"
else
  echo "[run] WARNUNG: Browser-Desktop konnte nicht starten:"
  cat /tmp/xvnc.log || true
  export DISPLAY=$VNC_DISPLAY
fi

# mirror the desktop server's messages about connections/errors into the add-on log
(tail -n +1 -F /tmp/xvnc.log 2>/dev/null | grep --line-buffered -iE "connect|auth|error|fail|denied|websocket|closing" \
  | sed -u 's/^/[xvnc] /') &

# only Home Assistant ingress (172.30.32.2) may reach the desktop
VNC_USER=user VNC_PW="$VNC_PW" python /opt/app/ingress_guard.py &

# no GPU in the add-on: let Chromium render WebGL in software
export KLEINANZEIGEN_BOT_CHROMIUM_FLAGS="--enable-unsafe-swiftshader"

cd /opt/app
export VNC_PW
exec python /opt/app/main.py
