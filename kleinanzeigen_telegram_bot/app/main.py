"""Telegram bot: photo -> ad draft -> review -> publish on kleinanzeigen.de."""
from __future__ import annotations

import asyncio
import html
import logging
import re
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters,
)

import adactions
import ai
import diagnostics
import drafts
import imaging
import pricing
import publisher
import selftest
import settings as settings_mod
import submemory

S = settings_mod.load()
logging.basicConfig(
    level=getattr(logging, S.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bot")

COLLECT_SECONDS = 4          # wait for further photos of the same item (albums)
_pending: dict[int, asyncio.Task] = {}

SHIP_LABEL = {"S": "DHL 2 kg / Hermes Päckchen", "M": "DHL 5 kg / Hermes M", "L": "DHL 10 kg / Hermes L"}

HELP = (
    "<b>Kleinanzeigen-Bot</b>\n\n"
    "1. Schick mir ein oder mehrere Fotos eines Artikels (gern als Album).\n"
    "2. Optional als Bildunterschrift oder Nachricht: Zustand, Zubehör, Mängel, Wunschpreis.\n"
    "3. Du bekommst einen Entwurf zum Prüfen.\n"
    "4. ✅ stellt die Anzeige online, ✏️ ändert sie per Textanweisung.\n\n"
    "<b>Befehle</b>\n"
    "/login – manuelle Anmeldung bei Kleinanzeigen (Captcha/SMS) im „Kleinanzeigen-Browser“ in HA\n"
    "/anzeigen – deine eingestellten Anzeigen: verlängern, reservieren, wieder aktivieren\n"
    "/status – Selbsttest: Version, Zugangsdaten, Freistellen, Browser-Desktop\n"
    "/hilfe – diese Hilfe\n\n"
    "<b>Wenn etwas nicht geht</b>\n"
    "• <i>Guthaben leer</i>: <a href=\"https://console.anthropic.com/settings/billing\">Anthropic Console → Billing</a>\n"
    "• <i>API-Schlüssel ungültig</i>: <a href=\"https://console.anthropic.com/settings/keys\">Console → API Keys</a>, "
    "neuen Schlüssel im Add-on eintragen\n"
    "• <i>Captcha / SMS / Anmeldung fehlgeschlagen</i>: /login ausführen, im „Kleinanzeigen-Browser“ anmelden\n"
    "• <i>Zugangsdaten falsch</i>: Add-on → Konfiguration → Kleinanzeigen-E-Mail/Passwort\n"
    "• <i>Bot reagiert gar nicht</i>: Add-on läuft? Bot-Token und deine Telegram-ID in der Konfiguration prüfen\n"
    "• Details stehen immer im Add-on-Log (Einstellungen → Add-ons → Kleinanzeigen Telegram Bot → Protokoll)"
)

BILLING_URL = "https://console.anthropic.com/settings/billing"
KEYS_URL = "https://console.anthropic.com/settings/keys"


def friendly_error(e: Exception) -> str:
    """Turn technical errors into a hint where to look."""
    text = str(e)
    low = text.lower()
    name = type(e).__name__
    if "credit balance" in low or "billing" in low:
        return f"Das Anthropic-Guthaben ist aufgebraucht. Aufladen: {BILLING_URL}"
    if name == "AuthenticationError" or "invalid x-api-key" in low or "authentication" in low:
        return f"Der Anthropic-API-Schlüssel ist ungültig. Neuen anlegen: {KEYS_URL} und im Add-on eintragen."
    if name == "PermissionDeniedError":
        return f"Der API-Schlüssel hat keine Berechtigung für dieses Modell. Prüfen: {KEYS_URL}"
    if name == "NotFoundError" or "model" in low and "not found" in low:
        return "Das eingestellte Claude-Modell gibt es nicht. Add-on → Konfiguration → Claude-Modell prüfen."
    if name in ("RateLimitError", "OverloadedError", "InternalServerError") or "overloaded" in low:
        return "Claude ist gerade überlastet. Bitte in ein paar Minuten nochmal versuchen."
    if name in ("APIConnectionError", "APITimeoutError", "ConnectError"):
        return "Keine Verbindung zu Claude (Internet/DNS der HA-Instanz prüfen)."
    return f"{name}: {text[:300]} – Details im Add-on-Log."


# ---------------------------------------------------------------- helpers
def allowed(update: Update) -> bool:
    user = update.effective_user
    return bool(user and user.id in S.allowed_user_ids)


async def reject(update: Update) -> None:
    user = update.effective_user
    log.warning("Nachricht von nicht freigegebener ID %s ignoriert", user.id if user else "?")
    if not S.allowed_user_ids and update.effective_message:
        await update.effective_message.reply_text(
            f"Noch keine Telegram-ID freigegeben. Deine ID ist {user.id}.\n"
            "Trage sie im Add-on unter „allowed_user_ids“ ein und starte das Add-on neu."
        )


def esc(text: str) -> str:
    return html.escape(text or "")


def keyboard(d: drafts.Draft) -> InlineKeyboardMarkup:
    ship = "🤝 Nur Abholung" if d.shipping_type == "SHIPPING" else "📦 Versand & Abholung"
    rows = [
        [InlineKeyboardButton("✅ Online stellen", callback_data=f"pub:{d.id}")],
        [InlineKeyboardButton("✏️ Ändern", callback_data=f"edit:{d.id}"),
         InlineKeyboardButton("💶 Preis", callback_data=f"price:{d.id}"),
         InlineKeyboardButton("🔁 Festpreis" if d.price_type == "NEGOTIABLE" else "🔁 VB",
                              callback_data=f"ptype:{d.id}")],
        [InlineKeyboardButton(ship, callback_data=f"ship:{d.id}"),
         InlineKeyboardButton("📋 Nur Paket", callback_data=f"pkg:{d.id}")],
        [InlineKeyboardButton("❌ Verwerfen", callback_data=f"drop:{d.id}")],
    ]
    if d.cutout_done:
        label = "🖼 Originalfoto nehmen" if d.cutout_used else "🖼 Freigestellt nehmen"
        rows[-1].insert(0, InlineKeyboardButton(label, callback_data=f"img:{d.id}"))
    if not S.can_publish:
        rows.pop(0)
    return InlineKeyboardMarkup(rows)


def review_text(d: drafts.Draft) -> str:
    a = d.ai
    price = f"{d.price} € VB" if d.price_type == "NEGOTIABLE" else f"{d.price} € Festpreis"
    if d.shipping_type == "SHIPPING":
        size = a.get("package_size", "M")
        ship = f"📦 Versand ({SHIP_LABEL.get(size, size)}) & Abholung"
    else:
        ship = "🤝 Nur Abholung (zu groß für Paketversand)"
    lines = [
        "<b>Anzeigen-Entwurf – bitte prüfen</b>",
        "",
        f"<b>{esc(a.get('title'))}</b>",
        f"💶 {price}",
        f"📂 {esc(a.get('category') or 'Kategorie nicht erkannt – wird beim Einstellen gesucht')}",
        f"🏷 Zustand: {esc(ai.CONDITIONS.get(a.get('condition', ''), '?'))}",
        ship,
        "",
        esc(a.get("description")),
        "",
    ]
    p = d.price_info
    if p.get("source") == "vergleich":
        lines.append(f"<b>Preisbasis:</b> {p['count']} Vergleichsangebote, Spanne {p['low']}–{p['high']} €")
        for e in p.get("examples", []):
            lines.append(f"• <a href=\"{esc(e['url'])}\">{esc(e['title'][:50])}</a> – {e['price']} €")
    elif p.get("source") == "schaetzung":
        err = p.get("error") or ""
        why = "zu wenige Vergleichsangebote" if not err else (
            "Vergleichssuche lieferte keine Treffer" if err == "keine Angebote erkannt" else "Vergleichssuche nicht erreichbar")
        lines.append(f"<b>Preisbasis:</b> Schätzung der KI ({why}): {p.get('low')}–{p.get('high')} €")
        if a.get("price_reason"):
            lines.append(esc(a["price_reason"]))
    elif p.get("source") == "manuell":
        lines.append("<b>Preisbasis:</b> von dir festgelegt")
    if S.background != "off" and not d.cutout_used:
        if imaging.unavailable_reason():
            lines.append("ℹ️ Hintergrund nicht ersetzt – Freistellen läuft auf diesem System nicht (siehe Add-on-Log).")
        elif d.cutout_done:
            lines.append("ℹ️ Originalfoto verwendet – freigestellte Version war nicht sauber (umschaltbar mit 🖼).")
        else:
            lines.append("ℹ️ Hintergrund nicht ersetzt (kein klares Objekt erkannt) – Originalfoto verwendet.")
    if a.get("notes"):
        lines.append(f"⚠️ Bitte prüfen: {esc(a['notes'])}")
    if not S.can_publish:
        lines.append("ℹ️ Keine Kleinanzeigen-Zugangsdaten eingetragen – nur „Paket“ möglich.")
    text = "\n".join(lines)
    return text[:4000]


def apply_shipping(d: drafts.Draft) -> None:
    size = d.ai.get("package_size", "M")
    if S.default_shipping == "PICKUP":
        want_ship = False
    elif S.default_shipping == "SHIPPING":
        want_ship = True
    else:
        want_ship = bool(d.ai.get("shipping_possible"))
    d.shipping_type = "SHIPPING" if want_ship else "PICKUP"
    d.shipping_options = publisher.SHIPPING_OPTIONS.get(size, []) if want_ship else []


async def _send_photos(ctx: ContextTypes.DEFAULT_TYPE, d: drafts.Draft) -> None:
    names = d.images[:10]
    if len(names) == 1:
        await ctx.bot.send_photo(d.chat_id, d.path(names[0]).read_bytes())
    elif names:
        await ctx.bot.send_media_group(d.chat_id, [InputMediaPhoto(d.path(n).read_bytes()) for n in names])


async def send_review(ctx: ContextTypes.DEFAULT_TYPE, d: drafts.Draft, with_photos: bool = True) -> None:
    if with_photos:
        await _send_photos(ctx, d)
    msg = await ctx.bot.send_message(
        d.chat_id, review_text(d), parse_mode=ParseMode.HTML,
        reply_markup=keyboard(d), disable_web_page_preview=True,
    )
    d.review_message_id = msg.message_id
    d.state = "review"
    d.save()


async def send_package(ctx: ContextTypes.DEFAULT_TYPE, d: drafts.Draft) -> None:
    """Everything for manual posting in the app, one item per message for easy copying."""
    await _send_photos(ctx, d)
    await ctx.bot.send_message(d.chat_id, "<b>Paket zum Selbsteinstellen</b> – Titel, Preis, Text folgen einzeln:",
                               parse_mode=ParseMode.HTML)
    await ctx.bot.send_message(d.chat_id, d.ai.get("title", ""))
    await ctx.bot.send_message(d.chat_id, str(d.price))
    await ctx.bot.send_message(d.chat_id, "Preisart: " + ("VB" if d.price_type == "NEGOTIABLE" else "Festpreis"))
    await ctx.bot.send_message(d.chat_id, d.ai.get("description", ""))
    extra = [f"Kategorie: {d.ai.get('category') or '-'}",
             f"Zustand: {ai.CONDITIONS.get(d.ai.get('condition', ''), '-')}",
             "Versand: " + ("Versand möglich (" + SHIP_LABEL.get(d.ai.get('package_size', 'M'), '-') + "), Abholung ebenfalls"
                            if d.shipping_type == "SHIPPING" else "nur Abholung")]
    await ctx.bot.send_message(d.chat_id, "\n".join(extra))


# ---------------------------------------------------------------- processing
async def process_draft(ctx: ContextTypes.DEFAULT_TYPE, draft_id: str) -> None:
    await asyncio.sleep(COLLECT_SECONDS)
    d = drafts.load(draft_id)
    if not d or d.state != "collecting" or not d.originals:
        return
    d.state = "processing"
    d.save()
    status = await ctx.bot.send_message(d.chat_id, f"⏳ Erstelle Anzeige aus {len(d.originals)} Foto(s) … das dauert etwa 1–2 Minuten.")
    t0 = time.time()
    log.info("Entwurf %s: %d Foto(s), Hinweise: %s", d.id, len(d.originals), "ja" if d.hints else "nein")
    try:
        # 1. images: first photo cut out, the rest only rotated/resized
        images = ["img_01.jpg"]
        await asyncio.to_thread(imaging.prepare_plain, d.path(d.originals[0]), d.path("img_01.jpg"))
        d.cutout_done = False
        if S.background != "off":
            _, d.cutout_done = await asyncio.to_thread(
                imaging.prepare_cutout, d.path(d.originals[0]), d.path("img_01_cut.jpg"), S.background)
        for i, name in enumerate(d.originals[1:], start=2):
            dst = d.path(f"img_{i:02d}.jpg")
            await asyncio.to_thread(imaging.prepare_plain, d.path(name), dst)
            images.append(dst.name)
        d.images = images

        # 2. Claude: recognise + write (originals give the AI more detail than the cut-out)
        log.info("Entwurf %s: Bilder fertig nach %.1f s (freigestellt: %s)", d.id, time.time() - t0, d.cutout_done)
        b64 = [await asyncio.to_thread(imaging.to_base64_jpeg, d.path(n)) for n in d.originals[:3]]
        cut_b64 = await asyncio.to_thread(imaging.to_base64_jpeg, d.path("img_01_cut.jpg")) if d.cutout_done else ""
        d.ai = await asyncio.to_thread(ai.analyze, S.anthropic_api_key, S.claude_model, b64,
                                       "\n".join(d.hints), cut_b64)
        # use the cut-out only if Claude rated it clean; missing rating -> original (safe side)
        d.cutout_used = bool(d.cutout_done and d.ai.get("cutout_ok") is True)
        if d.cutout_used:
            d.images[0] = "img_01_cut.jpg"
        log.info("Entwurf %s: Claude fertig nach %.1f s – „%s“, Kategorie: %s, Freistellung ok: %s",
                 d.id, time.time() - t0, d.ai.get("title"), d.ai.get("category") or "-", d.ai.get("cutout_ok"))

        # 3. price
        research = {"prices": [], "examples": [], "url": ""}
        if S.price_research and d.ai.get("search_query"):
            research = await asyncio.to_thread(pricing.research, d.ai["search_query"])
        d.price_info = pricing.summarize(research, d.ai.get("price_low", 0), d.ai.get("price_high", 0))
        log.info("Preis für %s: %s € (Quelle: %s, %s Vergleichsangebote)", d.id, d.price_info.get("price"),
                 d.price_info.get("source"), d.price_info.get("count", 0))
        d.price = d.price_info.get("price", 0)
        d.price_type = "FIXED" if S.default_price_type == "FEST" else "NEGOTIABLE"
        apply_shipping(d)
        d.save()
        await status.delete()
        await send_review(ctx, d)
    except Exception as e:  # noqa: BLE001
        log.exception("Entwurf %s fehlgeschlagen", d.id)
        d.state = "review" if d.ai else "discarded"
        d.save()
        await status.edit_text(f"Anzeige konnte nicht erstellt werden.\n{friendly_error(e)}\n"
                               "Danach das Foto erneut schicken.", disable_web_page_preview=True)


def schedule(ctx: ContextTypes.DEFAULT_TYPE, d: drafts.Draft) -> None:
    old = _pending.get(d.chat_id)
    if old and not old.done():
        old.cancel()
    _pending[d.chat_id] = asyncio.create_task(process_draft(ctx, d.id))


# ---------------------------------------------------------------- handlers
async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await reject(update)
    await update.message.reply_text(HELP + f"\n\nVersion {settings_mod.VERSION}", parse_mode=ParseMode.HTML)


async def cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await reject(update)
    lines = await asyncio.to_thread(diagnostics.collect, S, settings_mod.VERSION)
    running, _ = publisher.login_status()
    lines.append(f"Manuelle Anmeldung läuft gerade: {'ja' if running else 'nein'}")
    await update.message.reply_text("Selbsttest\n\n" + "\n".join(lines), disable_web_page_preview=True)


async def cmd_login(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await reject(update)
    if not S.can_publish:
        return await update.message.reply_text("Keine Kleinanzeigen-Zugangsdaten im Add-on eingetragen.")
    log.info("Befehl /login")
    await asyncio.to_thread(publisher.start_login, S)
    await asyncio.sleep(10)  # give the browser time to start; catch an immediate failure
    running, tail = publisher.login_status()
    if not running:
        return await update.message.reply_text(
            "Anmeldung konnte nicht gestartet werden. Letzte Meldungen:\n" + (tail or "-"))
    await update.message.reply_text(
        "<b>Manuelle Anmeldung gestartet</b>\n\n"
        "Öffne in Home Assistant in der Seitenleiste „Kleinanzeigen-Browser“, melde dich dort an "
        "(Captcha / SMS bestätigen) und drück danach auf „Fertig“.",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ Fertig angemeldet", callback_data="login:done")]]),
    )


async def on_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await reject(update)
    msg = update.message
    d = drafts.active_for_chat(msg.chat_id, ("collecting",)) or drafts.new(msg.chat_id)
    if msg.photo:
        tg_file = await msg.photo[-1].get_file()
    else:
        tg_file = await msg.document.get_file()
    name = f"orig_{len(d.originals) + 1:02d}.jpg"
    d.dir.mkdir(parents=True, exist_ok=True)
    await tg_file.download_to_drive(d.path(name))
    d.originals.append(name)
    if msg.caption:
        d.hints.append(msg.caption)
    d.save()
    schedule(ctx, d)


_PRICE_RE = re.compile(r"^\s*(\d{1,6})(?:[.,]\d{1,2})?\s*(€|eur|euro)?\s*(vb|fest|festpreis)?\s*$", re.I)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await reject(update)
    msg = update.message
    text = msg.text or ""

    d = drafts.active_for_chat(msg.chat_id, ("awaiting_price",))
    if d:
        m = _PRICE_RE.match(text)
        if not m:
            return await msg.reply_text("Bitte nur den Preis schicken, z. B. „45“, „45 VB“ oder „45 fest“.")
        d.price = int(m.group(1))
        d.price_type = "FIXED" if (m.group(3) or "").lower().startswith("fest") else "NEGOTIABLE"
        d.price_info = {"source": "manuell"}
        await send_review(ctx, d, with_photos=False)
        return

    d = drafts.active_for_chat(msg.chat_id, ("editing",))
    if d:
        status = await msg.reply_text("⏳ Passe den Entwurf an … dauert etwa eine halbe Minute.")
        try:
            current = {k: d.ai.get(k) for k in ("title", "description", "category", "condition",
                                                 "shipping_possible", "package_size")}
            current["price"] = d.price
            new = await asyncio.to_thread(ai.revise, S.anthropic_api_key, S.claude_model, current, text)
            old_cat = d.ai.get("category")
            for k in ("title", "description", "category", "condition", "package_size", "notes"):
                if k in new:
                    d.ai[k] = new[k]
            if d.ai.get("category") != old_cat:
                d.category_path = ""  # sub-selection belonged to the old category
            m = re.search(r"(\d{1,6})\s*(€|euro|eur)", text, re.I)
            if m:
                d.price = int(m.group(1))
                d.price_info = {"source": "manuell"}
            if d.shipping_type == "SHIPPING":
                d.shipping_options = publisher.SHIPPING_OPTIONS.get(d.ai.get("package_size", "M"), [])
            await status.delete()
            await send_review(ctx, d, with_photos=False)
        except Exception as e:  # noqa: BLE001
            log.exception("Änderung fehlgeschlagen")
            d.state = "review"
            d.save()
            await status.edit_text(f"Änderung fehlgeschlagen.\n{friendly_error(e)}", disable_web_page_preview=True)
        return

    d = drafts.active_for_chat(msg.chat_id, ("collecting",))
    if d:
        d.hints.append(text)
        d.save()
        schedule(ctx, d)
        return
    await msg.reply_text("Schick mir ein Foto des Artikels. /hilfe zeigt, wie es geht.")


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not allowed(update):
        await q.answer()
        return await reject(update)
    action, _, draft_id = (q.data or "").partition(":")
    sub_idx = None
    if action == "sub":
        draft_id, _, idx = draft_id.partition(":")
        sub_idx = int(idx) if idx.isdigit() else None
    log.info("Button %s für Entwurf %s", action, draft_id or "-")

    if action == "login":
        await q.answer("Prüfe Anmeldung …")
        tail = await asyncio.to_thread(publisher.finish_login)
        await q.edit_message_reply_markup(None)
        await ctx.bot.send_message(q.message.chat_id, "Anmeldung beendet. Letzte Meldungen:\n" + (tail or "-"))
        return

    if action in AD_ACTIONS:
        return await ad_button(q, ctx, action, draft_id)

    d = drafts.load(draft_id)
    if not d or d.state in ("published", "discarded"):
        await q.answer("Dieser Entwurf ist nicht mehr aktiv.")
        return
    if d.state in ("processing", "publishing"):
        await q.answer("Läuft gerade, bitte warten.")
        return
    await q.answer()

    if action == "sub":
        opts = d.ai.get("_sub_options") or []
        if sub_idx is None or sub_idx >= len(opts):
            return
        d.category_path = f"{d.ai.get('_sub_path')}/{opts[sub_idx]}"
        d.save()
        action = "pub"  # continue with publishing below
    if action == "pub":
        if not re.fullmatch(r"\d{5}", (S.contact_zipcode or "").strip()):
            await ctx.bot.send_message(
                d.chat_id, "<b>❌ Nicht veröffentlicht</b>\nIn der Add-on-Konfiguration fehlt eine gültige "
                "Postleitzahl (5-stellig). Bitte eintragen, Add-on neu starten und dann erneut ✅ drücken.",
                parse_mode=ParseMode.HTML)
            return
        if not 10 <= len(d.ai.get("title", "")) <= 65:
            await ctx.bot.send_message(d.chat_id, "Der Titel muss 10 bis 65 Zeichen lang sein – bitte über ✏️ anpassen.")
            return
        d.state = "publishing"
        d.save()
        await q.edit_message_reply_markup(None)
        status = await ctx.bot.send_message(d.chat_id, "⏳ Stelle die Anzeige bei Kleinanzeigen ein … das kann bis zu 5 Minuten dauern. Du bekommst hier Bescheid, sobald sie online ist.")
        if not d.category_path:
            parent, known = submemory.options_for(d.ai.get("category", ""))
            if known:
                try:
                    pre = await asyncio.to_thread(ai.pick_option, S.anthropic_api_key, S.claude_model, d.ai, known)
                except Exception:  # noqa: BLE001
                    log.exception("Gemerkte Unterkategorie konnte nicht gewählt werden")
                    pre = ""
                if pre:
                    d.category_path = f"{parent}/{pre}"
                    d.save()
                    log.info("Unterkategorie vorab gewählt (gemerkt): %s", d.category_path)
        res = await asyncio.to_thread(publisher.publish, S, d)
        sub = res.get("needs_subcategory")
        if sub:
            submemory.remember(sub["path"], sub["options"])
        if sub and d.category_path and not d.category_path.startswith(sub["path"] + "/"):
            d.category_path = ""  # pre-selection did not fit -> let the normal path below handle it
        if sub and not d.category_path:
            choice = ""
            try:
                choice = await asyncio.to_thread(ai.pick_option, S.anthropic_api_key, S.claude_model, d.ai,
                                                 sub["options"])
            except Exception:  # noqa: BLE001
                log.exception("Unterkategorie konnte nicht automatisch gewählt werden")
            if choice:
                d.category_path = f"{sub['path']}/{choice}"
                d.save()
                log.info("Unterkategorie automatisch gewählt: %s", d.category_path)
                await status.edit_text(f"⏳ Kleinanzeigen wollte eine genauere Kategorie – gewählt: {choice}. "
                                       "Stelle erneut ein …")
                res = await asyncio.to_thread(publisher.publish, S, d)
                sub = res.get("needs_subcategory")
                if sub:
                    submemory.remember(sub["path"], sub["options"])
            if not choice or sub:
                d.state = "review"
                d.save()
                opts = sub["options"][:12]
                rows = [[InlineKeyboardButton(o.replace("_", " "), callback_data=f"sub:{d.id}:{i}")]
                        for i, o in enumerate(opts)]
                d.ai["_sub_path"], d.ai["_sub_options"] = sub["path"], opts
                d.save()
                await status.edit_text("Kleinanzeigen verlangt eine genauere Kategorie. Bitte wählen – "
                                       "danach wird automatisch eingestellt:",
                                       reply_markup=InlineKeyboardMarkup(rows))
                return
        if res["ok"]:
            d.state = "published"
            d.ad_id, d.ad_url = res["ad_id"], res["url"]
            d.save()
            await status.edit_text(
                f"<b>✅ Anzeige ist online</b>\n{esc(d.ai.get('title', ''))}\n\n"
                f"Ansehen: {res['url']}\n"
                "Alle Anzeigen: https://www.kleinanzeigen.de/m-meine-anzeigen.html",
                parse_mode=ParseMode.HTML)
        else:
            d.state = "review"
            d.save()
            await status.edit_text(
                f"<b>❌ Nicht veröffentlicht</b>\n{esc(res['reason'])}\n\n"
                "Der Entwurf bleibt erhalten: nach der Korrektur einfach erneut ✅ drücken – "
                "oder 📋 für das Paket zum Selbsteinstellen.",
                parse_mode=ParseMode.HTML, disable_web_page_preview=True)
            log.warning("Publish fehlgeschlagen: %s", res["reason"])
            await send_review(ctx, d, with_photos=False)
    elif action == "edit":
        d.state = "editing"
        d.save()
        await ctx.bot.send_message(d.chat_id, "Was soll ich ändern? Schreib es einfach, z. B. "
                                              "„Titel kürzer“, „Kabel ist dabei“ oder „Zustand gut“.")
    elif action == "price":
        d.state = "awaiting_price"
        d.save()
        await ctx.bot.send_message(d.chat_id, "Neuer Preis? z. B. „45“, „45 VB“ oder „45 fest“.")
    elif action == "ptype":
        d.price_type = "FIXED" if d.price_type == "NEGOTIABLE" else "NEGOTIABLE"
        d.save()
        await q.edit_message_text(review_text(d), parse_mode=ParseMode.HTML,
                                  reply_markup=keyboard(d), disable_web_page_preview=True)
    elif action == "ship":
        if d.shipping_type == "SHIPPING":
            d.shipping_type, d.shipping_options = "PICKUP", []
        else:
            d.shipping_type = "SHIPPING"
            d.shipping_options = publisher.SHIPPING_OPTIONS.get(d.ai.get("package_size", "M"), [])
        d.save()
        await q.edit_message_text(review_text(d), parse_mode=ParseMode.HTML,
                                  reply_markup=keyboard(d), disable_web_page_preview=True)
    elif action == "img":
        if not d.path("img_01_cut.jpg").exists():
            await ctx.bot.send_message(d.chat_id, "Für diesen Entwurf gibt es keine zweite Bildversion.")
            return
        d.cutout_used = not d.cutout_used
        d.images[0] = "img_01_cut.jpg" if d.cutout_used else "img_01.jpg"
        d.save()
        await q.edit_message_reply_markup(None)
        await send_review(ctx, d)
    elif action == "pkg":
        await send_package(ctx, d)
    elif action == "drop":
        d.state = "discarded"
        d.save()
        await q.edit_message_reply_markup(None)
        await ctx.bot.send_message(d.chat_id, "Entwurf verworfen.")


# ---------------------------------------------------------------- /anzeigen
AD_ACTIONS = {"adext": "extend", "adres": "reserve", "adact": "activate", "adhide": ""}
_ad_busy: set[str] = set()


def _published(limit: int = 10) -> list[drafts.Draft]:
    ads = [d for d in drafts.all_drafts() if d.state == "published" and d.ad_id and not d.hidden]
    return list(reversed(ads))[:limit]


def _ad_line(d: drafts.Draft) -> str:
    state = "⏸ reserviert" if d.reserved else "🟢 online"
    when = time.strftime("%d.%m.", time.localtime(d.created))
    return (f"<b>{esc(d.ai.get('title', ''))}</b>\n{d.price} € · {state} · seit {when}\n"
            f"<a href=\"{d.ad_url}\">Ansehen</a>")


def _ad_keyboard(d: drafts.Draft) -> InlineKeyboardMarkup:
    toggle = (InlineKeyboardButton("▶️ Aktivieren", callback_data=f"adact:{d.id}") if d.reserved
              else InlineKeyboardButton("⏸ Reservieren", callback_data=f"adres:{d.id}"))
    return InlineKeyboardMarkup([[InlineKeyboardButton("🔁 Verlängern", callback_data=f"adext:{d.id}"), toggle],
                                 [InlineKeyboardButton("🙈 Aus Liste ausblenden", callback_data=f"adhide:{d.id}")]])


async def cmd_ads(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not allowed(update):
        return await reject(update)
    ads = _published()
    if not ads:
        await update.message.reply_text("Noch keine über den Bot eingestellten Anzeigen.")
        return
    await update.message.reply_text(
        f"<b>Deine Anzeigen</b> ({len(ads)}, neueste zuerst)\nVerlängern geht ab 8 Tage vor Ablauf. "
        "Hast du eine Anzeige direkt bei Kleinanzeigen gelöscht, blende sie hier einfach aus.",
        parse_mode=ParseMode.HTML)
    for d in ads:
        await update.message.reply_text(_ad_line(d), parse_mode=ParseMode.HTML, reply_markup=_ad_keyboard(d),
                                        disable_web_page_preview=True)


async def ad_button(q, ctx: ContextTypes.DEFAULT_TYPE, action: str, draft_id: str) -> None:
    d = drafts.load(draft_id)
    if not d or d.state != "published" or not d.ad_id:
        await q.answer("Anzeige nicht mehr vorhanden.")
        return
    if action == "adhide":
        d.hidden = True
        d.save()
        await q.answer("Ausgeblendet")
        await q.edit_message_reply_markup(None)
        return
    if draft_id in _ad_busy:
        await q.answer("Läuft gerade, bitte warten.")
        return
    cmd = AD_ACTIONS[action]
    _ad_busy.add(draft_id)
    try:
        await q.answer("Wird erledigt …")
        await q.edit_message_text(_ad_line(d) + "\n\n⏳ Läuft … das kann bis zu 5 Minuten dauern.", parse_mode=ParseMode.HTML,
                                  disable_web_page_preview=True)
        res = await asyncio.to_thread(adactions.ad_command, S, cmd, d.ad_id)
        if res["ok"] and cmd in ("reserve", "activate"):
            d.reserved = cmd == "reserve"
            d.save()
        mark = "✅" if res["ok"] else "❌"
        await q.edit_message_text(f"{_ad_line(d)}\n\n{mark} {esc(res['reason'])}", parse_mode=ParseMode.HTML,
                                  reply_markup=_ad_keyboard(d), disable_web_page_preview=True)
    finally:
        _ad_busy.discard(draft_id)


# ---------------------------------------------------------------- housekeeping
async def _cleanup_loop() -> None:
    """Once at start and then daily: remove old drafts, photos and logs."""
    while True:
        try:
            await asyncio.to_thread(drafts.cleanup)
        except Exception:  # noqa: BLE001
            log.exception("Aufräumen fehlgeschlagen")
        await asyncio.sleep(86400)


# ---------------------------------------------------------------- startup
async def on_startup(app: Application) -> None:
    """Restart safety: tell the user about drafts that were interrupted."""
    publisher.write_config(S)
    await asyncio.to_thread(diagnostics.run, S, settings_mod.VERSION)
    now = time.time()
    for d in drafts.all_drafts():
        if now - d.created > 2 * 86400:
            continue
        if d.state == "publishing":
            d.state = "review"
            d.save()
            await app.bot.send_message(
                d.chat_id,
                f"Der Bot wurde während des Einstellens von „{d.ai.get('title', '')}“ neu gestartet.\n"
                "Bitte erst in der Kleinanzeigen-App prüfen, ob die Anzeige online ist, bevor du erneut ✅ drückst.",
                reply_markup=keyboard(d),
            )
        elif d.state in ("collecting", "processing"):
            d.state = "discarded"
            d.save()
            await app.bot.send_message(d.chat_id, "Ein Entwurf wurde durch einen Neustart unterbrochen – "
                                                  "bitte die Fotos noch einmal schicken.")
    app.bot_data["cleanup"] = asyncio.create_task(_cleanup_loop())  # keep a reference
    app.bot_data["selftest"] = asyncio.create_task(selftest.loop(S, app.bot.get_me, friendly_error))
    log.info("Kleinanzeigen-Bot %s gestartet", settings_mod.VERSION)


def main() -> None:
    if not S.telegram_bot_token or not S.anthropic_api_key:
        log.error("Bitte telegram_bot_token und anthropic_api_key in der Add-on-Konfiguration eintragen.")
        while True:  # keep the add-on running so the log stays visible, no restart loop
            time.sleep(3600)
    app = Application.builder().token(S.telegram_bot_token).post_init(on_startup).build()
    app.add_handler(CommandHandler(["start", "hilfe", "help"], cmd_help))
    app.add_handler(CommandHandler("login", cmd_login))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("anzeigen", cmd_ads))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, on_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_button))
    # drop_pending_updates=False: photos sent while the add-on was down are still processed
    app.run_polling(allowed_updates=Update.ALL_TYPES, drop_pending_updates=False)


if __name__ == "__main__":
    main()
