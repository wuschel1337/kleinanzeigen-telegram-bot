# Kleinanzeigen Telegram Bot für Home Assistant

[![Home Assistant Add-on](https://img.shields.io/badge/Home%20Assistant-Add--on-41BDF5.svg)](https://www.home-assistant.io/addons/)
[![Version](https://img.shields.io/github/v/release/wuschel1337/kleinanzeigen-telegram-bot?label=Version)](https://github.com/wuschel1337/kleinanzeigen-telegram-bot/releases)
[![CI](https://github.com/wuschel1337/kleinanzeigen-telegram-bot/actions/workflows/ci.yml/badge.svg)](https://github.com/wuschel1337/kleinanzeigen-telegram-bot/actions/workflows/ci.yml)
[![Lizenz: MIT](https://img.shields.io/badge/Lizenz-MIT-green.svg)](LICENSE)

Add-on für Home Assistant: Du schickst einem Telegram-Bot ein Foto, bekommst eine fertige Kleinanzeige mit Bild, Titel, Text und Preisvorschlag zurück und stellst sie mit einem Tipp auf kleinanzeigen.de online.

## Funktionen

- Hintergrund des ersten Fotos wird ersetzt, auf Wunsch bleibt das Original
- Titel, Beschreibung, Kategorie, Zustand und Versandart werden vorgeschlagen
- Preisvorschlag anhand vergleichbarer Angebote in der öffentlichen Suche
- Entwurf in Telegram prüfen und per Button oder Text anpassen
- Veröffentlichen über [kleinanzeigen-bot](https://github.com/Second-Hand-Friends/kleinanzeigen-bot), Rückmeldung mit Link zur Anzeige
- `/anzeigen`: eingestellte Anzeigen verlängern, reservieren und wieder aktivieren

## Voraussetzungen

- Home Assistant OS oder Home Assistant Supervised. Add-ons gibt es nur dort, nicht bei einer Installation per Docker-Container oder Python.
- Ein Rechner mit amd64 (x86-64-v2) oder aarch64. Läuft Home Assistant in einer VM, darf der CPU-Typ nicht `kvm64` sein, z. B. `host` oder `x86-64-v2-AES` nehmen. Sonst geht alles außer dem Freistellen.
- Telegram auf dem Handy und ein eigener Bot. Den legst du in Telegram bei [@BotFather](https://t.me/BotFather) mit `/newbot` an und bekommst dabei den Token.
- Ein API-Schlüssel von [console.anthropic.com](https://console.anthropic.com) mit etwas Guthaben. Die API wird pro Anfrage abgerechnet und ist nicht im Claude-Abo enthalten. Ein Entwurf kostet einige Cent.
- Ein Konto bei kleinanzeigen.de

## Installation

[![Add-on-Repository hinzufügen](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fwuschel1337%2Fkleinanzeigen-telegram-bot)

1. Auf den Button klicken oder in Home Assistant *Einstellungen → Add-ons → Add-on Store → ⋮ → Repositories* öffnen und `https://github.com/wuschel1337/kleinanzeigen-telegram-bot` hinzufügen.
2. *Kleinanzeigen Telegram Bot* installieren.
3. Konfiguration ausfüllen (siehe unten) und das Add-on starten.

## Einrichtung

| Option | Bedeutung |
|---|---|
| Telegram-Bot-Token | Token von @BotFather |
| Erlaubte Telegram-IDs | wer den Bot nutzen darf. Einfach dem Bot schreiben, er antwortet mit deiner ID. |
| Anthropic-API-Schlüssel | für Erkennung und Text |
| Kleinanzeigen-E-Mail / Passwort | Zugang zum Konto |
| Kontakt-Name, Postleitzahl | erscheinen in der Anzeige, die PLZ muss 5-stellig sein |
| Versand | `AUTO` (Versand und Abholung, bei großen Artikeln nur Abholung), `PICKUP` oder `SHIPPING` |
| Preisart | `VB` oder `FEST`, im Entwurf umschaltbar |
| Bildhintergrund | `white`, `lightgrey` oder `off` |

Kleinanzeigen verlangt bei neuen Geräten meist eine Bestätigung. Dafür einmal `/login` an den Bot schicken und im *Kleinanzeigen-Browser* in der Seitenleiste von Home Assistant anmelden. Die Anleitung dazu steht in der [Dokumentation](kleinanzeigen_telegram_bot/DOCS.md).

## Nutzung

1. Foto oder Album an den Bot schicken, Infos wie Zustand oder Zubehör gern als Bildunterschrift.
2. Entwurf prüfen und bei Bedarf anpassen.
3. ✅ drücken. Nach ein bis zwei Minuten kommt der Link zur Anzeige.

Befehle: `/anzeigen`, `/login`, `/status` (Selbsttest), `/hilfe`.

## Probleme

`/status` zeigt, ob alles eingerichtet ist. Fehlermeldungen des Bots nennen die Ursache und wo man sie behebt. Details stehen im Protokoll des Add-ons.

- **Guthaben leer / Schlüssel ungültig:** in der [Anthropic Console](https://console.anthropic.com/settings/billing) aufladen bzw. neuen Schlüssel eintragen.
- **Captcha, SMS oder Anmeldung fehlgeschlagen:** `/login` und im Kleinanzeigen-Browser anmelden.
- **Ungültige Postleitzahl:** in der Konfiguration eine 5-stellige PLZ eintragen.

## Hinweise

Die Verwendung automatisierter Werkzeuge kann gegen die Nutzungsbedingungen von kleinanzeigen.de verstoßen. Nutzung auf eigenes Risiko. Privates Projekt ohne Verbindung zu Kleinanzeigen.

Verwendet [kleinanzeigen-bot](https://github.com/Second-Hand-Friends/kleinanzeigen-bot) (AGPL-3.0) als Basis-Image, [rembg](https://github.com/danielgatis/rembg) zum Freistellen und [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot). Der Code dieses Repositories steht unter MIT.
