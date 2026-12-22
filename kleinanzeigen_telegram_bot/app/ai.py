"""Claude: recognise the item and write the ad (title, text, category, condition)."""
from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path

import anthropic
import yaml

from settings import CATEGORIES_FILE

log = logging.getLogger(__name__)

# Categories that make no sense for selling single items from a photo
_EXCLUDED_PREFIXES = (
    "Auto, Rad & Boot > Autos >",
    "Dienstleistungen",
    "Immobilien",
    "Jobs",
    "Haustiere",
    "Unterricht & Kurse",
    "Nachbarschaftshilfe",
)

CONDITIONS = {
    "new": "Neu",
    "like_new": "Sehr gut",
    "ok": "Gut",
    "alright": "In Ordnung",
    "defect": "Defekt",
}

TOOL = {
    "name": "anzeige_entwurf",
    "description": "Gibt den fertigen Entwurf einer Kleinanzeige zurück.",
    "input_schema": {
        "type": "object",
        "properties": {
            "artikel": {"type": "string", "description": "Kurze Bezeichnung des erkannten Artikels (Marke, Modell, Typ)."},
            "title": {"type": "string", "description": "Anzeigentitel, 10 bis 65 Zeichen, konkret mit Marke/Modell."},
            "description": {"type": "string", "description": "Anzeigentext auf Deutsch, sachlich und ehrlich, mit Absätzen."},
            "category": {"type": "string", "description": "Exakt ein Eintrag aus der Kategorienliste."},
            "condition": {"type": "string", "enum": list(CONDITIONS)},
            "shipping_possible": {"type": "boolean", "description": "Passt der Artikel in ein normales Paket (bis 31,5 kg, übliche Paketmaße)? Nur false bei zu großen/sperrigen Artikeln wie Möbeln."},
            "package_size": {"type": "string", "enum": ["S", "M", "L"], "description": "S bis 2 kg/klein, M bis 5 kg, L bis 31,5 kg."},
            "search_query": {"type": "string", "description": "2–5 Suchwörter, mit denen man vergleichbare Angebote bei Kleinanzeigen findet."},
            "price_low": {"type": "integer", "description": "Eigene Schätzung: unterer Gebrauchtpreis in Euro."},
            "price_high": {"type": "integer", "description": "Eigene Schätzung: oberer Gebrauchtpreis in Euro."},
            "price_reason": {"type": "string", "description": "Ein Satz, worauf die Schätzung beruht."},
            "notes": {"type": "string", "description": "Was der Verkäufer prüfen oder ergänzen sollte (unsicher erkannte Details). Leer, wenn nichts."},
            "cutout_ok": {"type": "boolean", "description": "Nur wenn ein freigestelltes Bild mitgeschickt wurde: true, wenn es sauber ist (Artikel vollständig, glatte Kanten, keine Reste vom alten Hintergrund, keine fehlenden Teile), sonst false."},
        },
        "required": [
            "artikel", "title", "description", "category", "condition", "shipping_possible",
            "package_size", "search_query", "price_low", "price_high", "price_reason", "notes",
        ],
    },
}

SYSTEM_RULES = """Du erstellst Verkaufsanzeigen für kleinanzeigen.de für einen privaten Verkäufer.
Antworte ausschließlich, indem du das Werkzeug "anzeige_entwurf" mit allen Feldern aufrufst – kein Fließtext.

Regeln:
- Beschreibe nur, was auf den Fotos sichtbar ist oder was der Verkäufer selbst angegeben hat. Erfinde keine Details (kein Alter, keine Funktionstests, kein Zubehör, keine Maße), die nicht belegt sind.
- Der Anzeigentext ist aus Sicht des Verkäufers geschrieben und fertig zum Einstellen: niemals Fotos, Bilder, KI oder „ich kann nicht erkennen/sagen“ erwähnen, keine Hinweise an den Käufer, etwas „vor dem Kauf zu erfragen“.
- Was unsicher oder nicht erkennbar ist (genaues Modell, Vollständigkeit, Funktion), lässt du im Text weg und nennst es nur in "notes".
- Titel: 10 bis 65 Zeichen, Marke und Modell zuerst, keine Großbuchstaben-Orgien, keine Emojis.
- Text: 3–8 kurze Zeilen bzw. Absätze, freundlich und sachlich, sichtbare Gebrauchsspuren ehrlich nennen. Keine Telefonnummern, keine Links.
- Zustand: new = neu/originalverpackt, like_new = sehr gut, ok = gut mit leichten Spuren, alright = deutliche Spuren, defect = defekt.
- Kategorie: wähle exakt einen Eintrag aus der folgenden Liste (Text vor dem Doppelpunkt, ohne die ID).
- Preis: realistische Gebrauchtpreise in Deutschland, keine Neupreise.
- Versand: Standard ist „Versand und Abholung möglich“. Nur wenn der Artikel nicht in ein Paket passt, „nur Abholung“. Erwähne das kurz am Ende des Textes.

Kategorienliste:
"""


@lru_cache(maxsize=1)
def categories() -> dict[str, str]:
    data = yaml.safe_load(Path(CATEGORIES_FILE).read_text(encoding="utf-8")) or {}
    return {k: str(v) for k, v in data.items() if not k.startswith(_EXCLUDED_PREFIXES)}


def _system() -> list[dict]:
    cat_text = "\n".join(categories().keys())
    # cached: the long category list is the same for every request
    return [{"type": "text", "text": SYSTEM_RULES + cat_text, "cache_control": {"type": "ephemeral"}}]


def _call(api_key: str, model: str, content: list[dict]) -> dict:
    client = anthropic.Anthropic(api_key=api_key)
    msg = client.messages.create(
        model=model,
        max_tokens=1500,
        system=_system(),
        tools=[TOOL],
        # "auto": newer models reject a forced tool_choice ("tool"/"any");
        # the system prompt tells the model to answer only via the tool.
        tool_choice={"type": "auto"},
        messages=[{"role": "user", "content": content}],
    )
    u = getattr(msg, "usage", None)
    if u is not None:
        log.info("Claude-Verbrauch: %s Eingabe-Tokens (Cache gelesen %s, geschrieben %s), %s Ausgabe-Tokens",
                 getattr(u, "input_tokens", "?"), getattr(u, "cache_read_input_tokens", 0) or 0,
                 getattr(u, "cache_creation_input_tokens", 0) or 0, getattr(u, "output_tokens", "?"))
    text_parts = []
    for block in msg.content:
        if block.type == "tool_use" and block.name == TOOL["name"]:
            return _sanitize(dict(block.input))
        if block.type == "text":
            text_parts.append(block.text)
    # fallback: model answered with JSON text instead of calling the tool
    parsed = _json_from_text("\n".join(text_parts))
    if parsed:
        return _sanitize(parsed)
    raise RuntimeError("Claude hat keinen Entwurf geliefert")


def ping(api_key: str, model: str) -> None:
    """Smallest possible real request: fails if key, credit or model no longer work."""
    anthropic.Anthropic(api_key=api_key).messages.create(
        model=model, max_tokens=16, messages=[{"role": "user", "content": "Antworte mit ok."}])


def _json_from_text(text: str) -> dict | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) and "title" in data and "description" in data else None


def _sanitize(d: dict) -> dict:
    d["title"] = (d.get("title") or "").strip()[:65]
    if d.get("category") not in categories():
        log.warning("Unbekannte Kategorie von Claude: %r", d.get("category"))
        d["category"] = ""
    if d.get("condition") not in CONDITIONS:
        d["condition"] = "ok"
    if d.get("package_size") not in ("S", "M", "L"):
        d["package_size"] = "M"
    for k in ("price_low", "price_high"):
        try:
            d[k] = max(0, int(d.get(k) or 0))
        except (TypeError, ValueError):
            d[k] = 0
    return d


def analyze(api_key: str, model: str, images_b64: list[str], hints: str, cutout_b64: str = "") -> dict:
    content: list[dict] = [
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": b64}}
        for b64 in images_b64[:4]
    ]
    text = "Erstelle die Anzeige für den Artikel auf den Fotos."
    if cutout_b64:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": cutout_b64}})
        text = (f"Die ersten {len(images_b64[:4])} Bilder sind die Originalfotos. Das letzte Bild ist eine automatisch "
                "freigestellte Version des ersten Fotos. Erstelle die Anzeige anhand der Originalfotos und bewerte "
                "zwingend im Feld cutout_ok, ob die Freistellung sauber genug für eine Anzeige ist (im Zweifel false).")
    if hints.strip():
        text += f"\n\nAngaben des Verkäufers (haben Vorrang vor deiner Einschätzung):\n{hints.strip()}"
    content.append({"type": "text", "text": text})
    return _call(api_key, model, content)


def pick_option(api_key: str, model: str, ad: dict, options: list[str]) -> str:
    """Let Claude choose the matching sub-category value; returns "" if no valid answer."""
    client = anthropic.Anthropic(api_key=api_key)
    msg = client.messages.create(
        model=model, max_tokens=20,
        messages=[{"role": "user", "content": (
            "Kleinanzeigen verlangt für diese Anzeige eine genauere Unterkategorie.\n"
            f"Titel: {ad.get('title', '')}\nText: {ad.get('description', '')[:600]}\n\n"
            f"Mögliche Werte: {', '.join(options)}\n\n"
            "Antworte ausschließlich mit genau einem dieser Werte, ohne weiteren Text.")}],
    )
    answer = "".join(b.text for b in msg.content if b.type == "text").strip().strip("`'\". ")
    return answer if answer in options else ""


def revise(api_key: str, model: str, current: dict, instruction: str) -> dict:
    text = (
        "Hier ist der aktuelle Entwurf als JSON:\n"
        + json.dumps(current, ensure_ascii=False, indent=2)
        + "\n\nÄndere ihn nach dieser Anweisung des Verkäufers und gib den kompletten Entwurf zurück. "
        "Übernimm alles Unveränderte wörtlich.\n\nAnweisung: "
        + instruction.strip()
    )
    return _call(api_key, model, [{"type": "text", "text": text}])
