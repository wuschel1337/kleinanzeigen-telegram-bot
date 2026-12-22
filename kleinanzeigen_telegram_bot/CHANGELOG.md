# Changelog

## 2026.12.25

- Täglicher Funktionstest: prüft im Hintergrund Telegram, Claude (Schlüssel, Guthaben, Modell) und die Preissuche auf Kleinanzeigen. Das Ergebnis steht in Home Assistant im Sensor „Selbsttest“ (braucht MQTT). Es wird dabei nichts eingestellt und nicht angemeldet.

## 2026.12.24

- Wartehinweise nennen die ungefähre Dauer (Entwurf 1–2 Minuten, Veröffentlichen bis zu 5 Minuten)
- Erfolgsmeldung kommt 20 Sekunden schneller

## 2026.12.23

- `/status` zeigt die Version von kleinanzeigen-bot statt des Logos

## 2026.12.22

Erste öffentliche Version.

- Foto per Telegram, Entwurf mit freigestelltem Bild, Titel, Text, Kategorie und Preisvorschlag
- Entwurf per Button oder Text anpassen, VB oder Festpreis, Versand oder Abholung
- Veröffentlichen über kleinanzeigen-bot mit Rückmeldung und Link, nie doppelt
- Genauere Kategorien werden automatisch gewählt und gemerkt
- `/anzeigen` zum Verlängern, Reservieren und Aktivieren, `/login` mit Browser in Home Assistant, `/status` als Selbsttest
- Verständliche Fehlermeldungen mit Hinweis, wo man sie behebt
- Fertige Images für amd64 und aarch64, alte Entwürfe werden automatisch aufgeräumt
