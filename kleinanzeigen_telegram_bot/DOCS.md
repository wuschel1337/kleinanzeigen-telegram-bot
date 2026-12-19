# Kleinanzeigen Telegram Bot

Foto an deinen Telegram-Bot schicken, Entwurf prüfen, mit einem Tipp online stellen.

## Einrichtung

1. Bei [@BotFather](https://t.me/BotFather) mit `/newbot` einen eigenen Bot anlegen und den Token eintragen.
2. Unter [console.anthropic.com](https://console.anthropic.com) einen API-Schlüssel anlegen und eintragen. Die API wird pro Anfrage abgerechnet und ist nicht im Claude-Abo enthalten.
3. Kleinanzeigen-Zugangsdaten, Kontakt-Name und eine 5-stellige Postleitzahl eintragen.
4. Add-on starten und dem Bot schreiben. Er antwortet mit deiner Telegram-ID. Diese unter *Erlaubte Telegram-IDs* eintragen und das Add-on neu starten.
5. Einmal anmelden, siehe „Anmeldung bei Kleinanzeigen“.

## Ablauf

1. Ein oder mehrere Fotos eines Artikels schicken, gern als Album. Zustand, Zubehör oder Mängel als Bildunterschrift oder Nachricht dazuschreiben.
2. Der Bot ersetzt den Hintergrund des ersten Fotos, lässt Titel, Text, Kategorie, Zustand und Versand vorschlagen und sucht vergleichbare Angebote für den Preis.
3. Den Entwurf prüfen:

| Button | Wirkung |
|---|---|
| ✅ Online stellen | veröffentlicht die Anzeige und schickt danach den Link |
| ✏️ Ändern | Änderung als Text schreiben, z. B. „Titel kürzer“ oder „Kabel ist dabei“ |
| 💶 Preis | neuer Preis, z. B. `45`, `45 VB` oder `45 fest` |
| 🔁 VB / Festpreis | Preisart umschalten |
| 📦 / 🤝 | Versand und Abholung oder nur Abholung |
| 🖼 Originalfoto / Freigestellt | zwischen Originalfoto und freigestellter Version wechseln |
| 📋 Nur Paket | Bild, Titel, Preis und Text zum Selbsteinstellen |
| ❌ Verwerfen | Entwurf verwerfen |

Ist eine Freistellung unsauber, nimmt der Bot automatisch das Originalfoto. Verlangt Kleinanzeigen eine genauere Kategorie, wählt der Bot sie selbst und merkt sie sich für den nächsten ähnlichen Artikel.

## Befehle

- `/anzeigen` zeigt die über den Bot eingestellten Anzeigen. Verlängern geht ab 8 Tagen vor Ablauf. Reservieren nimmt eine Anzeige aus der Suche, ohne sie zu löschen. Eine direkt bei Kleinanzeigen gelöschte Anzeige blendest du hier aus.
- `/login` startet die manuelle Anmeldung.
- `/status` ist ein Selbsttest: Version, Zugangsdaten, Freistellen, Browser.
- `/hilfe` zeigt die Bedienung und wo man bei Fehlern nachsieht.

## Anmeldung bei Kleinanzeigen

Kleinanzeigen will neue Geräte meist per Captcha oder SMS bestätigen. Dafür hat das Add-on einen eigenen Browser:

1. `/login` an den Bot schicken.
2. In Home Assistant in der Seitenleiste *Kleinanzeigen-Browser* öffnen. Falls er fehlt, in der Add-on-Info „In Seitenleiste anzeigen“ einschalten.
3. Anmelden und bestätigen, dann im Bot auf *✅ Fertig angemeldet* tippen.

Die Anmeldung bleibt gespeichert, auch über Neustarts und Updates.

## Wenn etwas nicht klappt

Der Bot sagt bei jedem Fehler, woran es lag und was zu tun ist. Mehr steht im Protokoll des Add-ons.

| Meldung | Was hilft |
|---|---|
| Guthaben aufgebraucht | in der [Anthropic Console](https://console.anthropic.com/settings/billing) aufladen |
| API-Schlüssel ungültig | [neuen Schlüssel](https://console.anthropic.com/settings/keys) anlegen und eintragen |
| Captcha, SMS, Anmeldung fehlgeschlagen | `/login` und im Kleinanzeigen-Browser anmelden |
| Postleitzahl ungültig | 5-stellige PLZ in der Konfiguration eintragen |
| Bot antwortet nicht | läuft das Add-on? Token und Telegram-ID prüfen |

## Gut zu wissen

- Die Preisrecherche liest nur die öffentliche Suche. Findet sie zu wenig, ist der Preis als Schätzung gekennzeichnet.
- Der Bot stellt nur neue Anzeigen ein. Er löscht nichts und stellt nichts automatisch erneut ein.
- Alte Entwürfe werden automatisch entfernt: verworfene nach 30 Tagen, veröffentlichte nach 120 Tagen.
- Alle Daten liegen im Add-on (`/data`): Entwürfe, Anzeigen-Dateien, Browser-Profil, Protokolle.
- Die Verwendung automatisierter Werkzeuge kann gegen die Nutzungsbedingungen von kleinanzeigen.de verstoßen. Nutzung auf eigenes Risiko.
