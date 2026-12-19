"""Tiny HTTP/WebSocket forwarder in front of the browser desktop.

Home Assistant's ingress proxy connects from 172.30.32.2. Only that address
(and localhost) may reach the desktop; everything else is closed at once.
The desktop itself (KasmVNC) listens on 127.0.0.1 only and wants HTTP basic
auth, which the HA app cannot show. The guard therefore adds the desktop's
own credentials to every request it lets through (HA has already
authenticated the user at that point).
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os

LISTEN_PORT = int(os.environ.get("GUARD_LISTEN_PORT", "6080"))
TARGET_PORT = int(os.environ.get("GUARD_TARGET_PORT", "6081"))
ALLOWED = {"172.30.32.2", "127.0.0.1", "::1"}
AUTH = "Basic " + base64.b64encode(
    f"{os.environ.get('VNC_USER', 'user')}:{os.environ.get('VNC_PW', '')}".encode()).decode()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s ingress_guard: %(message)s")
log = logging.getLogger("ingress_guard")


async def _raw(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()  # half-close: let the other direction finish
    except (ConnectionError, asyncio.CancelledError, OSError):
        writer.close()


def _redirect_target(lines: list[str]) -> str | None:
    """The desktop page must be told where its WebSocket lives behind the HA ingress path.

    Without it the page tries /websockify at the HA root, never reaches the desktop and only
    shows its splash screen. So "/" and "/index.html" without parameters are redirected once
    to the same page with autoconnect + the full ingress path.
    """
    parts = lines[0].split(" ")
    if len(parts) < 2 or parts[0] != "GET" or parts[1] not in ("/", "/index.html", "/vnc.html"):
        return None
    ingress = next((ln.split(":", 1)[1].strip() for ln in lines[1:]
                    if ln.lower().startswith("x-ingress-path:")), "")
    if not ingress:
        return None
    ws_path = f"{ingress.strip('/')}/websockify"
    return (f"{ingress}/index.html?autoconnect=1&reconnect=1&resize=remote"
            f"&show_dot=1&path={ws_path}")


async def _requests(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                    client: asyncio.StreamWriter) -> None:
    """Client -> desktop: add the Authorization header to each HTTP request; raw after an upgrade."""
    try:
        while True:
            try:
                head = await reader.readuntil(b"\r\n\r\n")
            except asyncio.IncompleteReadError as e:
                if e.partial:
                    writer.write(e.partial)
                break
            lines = head.decode("latin-1").split("\r\n")
            target = _redirect_target(lines)
            if target:
                log.info("Desktop-Seite: leite um auf %s", target)
                client.write((f"HTTP/1.1 302 Found\r\nLocation: {target}\r\nContent-Length: 0\r\n"
                              "Cache-Control: no-store\r\n\r\n").encode("latin-1"))
                await client.drain()
                continue
            lines = [ln for ln in lines if not ln.lower().startswith("authorization:")]
            lines.insert(1, f"Authorization: {AUTH}")
            lower = head.lower()
            if b"upgrade: websocket" in lower:
                log.info("Desktop-Bildverbindung angefragt: %s", lines[0])
                if b"\r\norigin:" not in lower:  # KasmVNC refuses upgrades without Origin
                    lines.insert(1, "Origin: http://127.0.0.1")
            writer.write("\r\n".join(lines).encode("latin-1"))
            await writer.drain()
            if b"upgrade: websocket" in lower:
                await _raw(reader, writer)  # WebSocket: no more HTTP framing
                return
            length = 0
            for ln in lines:
                if ln.lower().startswith("content-length:"):
                    length = int(ln.split(":", 1)[1].strip() or 0)
            if length:
                writer.write(await reader.readexactly(length))
                await writer.drain()
        if writer.can_write_eof():
            writer.write_eof()
    except (ConnectionError, asyncio.CancelledError, OSError, asyncio.IncompleteReadError, ValueError):
        writer.close()


async def _first_response(t_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Log the status line of the desktop's first answer, then forward everything."""
    try:
        first = await t_reader.readline()
        if first:
            log.info("Desktop antwortet: %s", first.decode("latin-1").strip())
            writer.write(first)
            await writer.drain()
    except (ConnectionError, OSError):
        writer.close()
        return
    await _raw(t_reader, writer)


async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    peer = (writer.get_extra_info("peername") or ("?",))[0]
    if peer.removeprefix("::ffff:") not in ALLOWED:
        log.warning("Verbindung von %s abgelehnt (nur Home-Assistant-Ingress erlaubt)", peer)
        writer.close()
        return
    try:
        t_reader, t_writer = await asyncio.open_connection("127.0.0.1", TARGET_PORT)
    except OSError:
        writer.close()
        return
    try:
        await asyncio.gather(_requests(reader, t_writer, writer), _first_response(t_reader, writer))
    finally:
        t_writer.close()
        writer.close()


async def main() -> None:
    server = await asyncio.start_server(_handle, host="0.0.0.0", port=LISTEN_PORT)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
