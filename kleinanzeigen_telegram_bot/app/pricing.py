"""Price research: read comparable offers from the public Kleinanzeigen search (read only)."""
from __future__ import annotations

import logging
import re
import statistics
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup

log = logging.getLogger(__name__)

BASE = "https://www.kleinanzeigen.de"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "de-DE,de;q=0.9",
}
_PRICE_RE = re.compile(r"(\d{1,3}(?:\.\d{3})*|\d+)(?:,\d{1,2})?\s*€")


def search_url(query: str) -> str:
    slug = re.sub(r"\s+", "-", query.strip().lower())
    return f"{BASE}/s-{quote(slug)}/k0"


def _parse_price(text: str) -> int | None:
    m = _PRICE_RE.search(text or "")
    if not m:
        return None
    return int(m.group(1).replace(".", ""))


def _abs(href: str) -> str:
    return BASE + href if href and href.startswith("/") else href


def _parse_items(soup: BeautifulSoup) -> list[dict]:
    """Extract (title, price, url) of the result list.

    First the known markup (article.aditem); if that finds nothing, a generic
    fallback: every link to an ad (/s-anzeige/...) plus the nearest price text
    in its surrounding block, so small markup changes do not break the search.
    """
    items: list[dict] = []
    for art in soup.select("article.aditem"):
        price_el = art.select_one(".aditem-main--middle--price-shipping--price")
        title_el = art.select_one("a.ellipsis") or art.select_one("h2 a")
        price = _parse_price(price_el.get_text(" ", strip=True) if price_el else "")
        if price and price > 0:
            href = art.get("data-href") or (title_el.get("href") if title_el else "")
            items.append({"title": title_el.get_text(strip=True) if title_el else "", "price": price,
                          "url": _abs(href)})
    if items:
        return items

    seen: set[str] = set()
    for a in soup.select('a[href*="/s-anzeige/"]'):
        href = a.get("href", "").split("?")[0]
        if not href or href in seen:
            continue
        block, price = a, None
        for _ in range(6):  # walk up to the ad's container and look for a price there
            block = block.parent
            if block is None:
                break
            links = {x.get("href", "").split("?")[0] for x in block.select('a[href*="/s-anzeige/"]')}
            if len(links) > 1:  # reached a container of several ads -> no own price found
                break
            price = _parse_price(block.get_text(" ", strip=True))
            if price:
                break
        title = a.get_text(" ", strip=True) or a.get("title", "")
        if price and price > 0 and title:
            seen.add(href)
            items.append({"title": title, "price": price, "url": _abs(href)})
    return items


def _fetch(query: str, timeout: int) -> tuple[list[dict], dict]:
    url = search_url(query)
    r = requests.get(url, headers=HEADERS, timeout=timeout)
    info = {"url": r.url, "status": r.status_code, "len": len(r.text)}
    if r.status_code != 200:
        return [], info
    soup = BeautifulSoup(r.text, "html.parser")
    info["ad_links"] = len(soup.select('a[href*="/s-anzeige/"]'))
    info["no_results"] = "keine ergebnisse" in r.text.lower() or "leider nichts gefunden" in r.text.lower()
    return _parse_items(soup), info


def _shorter(query: str) -> str:
    """Drop filler words and keep the first three terms for a broader second search."""
    filler = {"bundle", "set", "inkl", "inklusive", "mit", "und", "plus", "original", "ovp", "neu"}
    words = [w for w in query.split() if w.lower().strip("+.,") not in filler]
    return " ".join(words[:3])


def research(query: str, timeout: int = 15) -> dict:
    """Return {"ok", "url", "prices", "examples", "error"}. Two searches at most."""
    result = {"ok": False, "url": search_url(query), "prices": [], "examples": [], "error": ""}
    try:
        tried = [query]
        items, info = _fetch(query, timeout)
        if len(items) < 3 and info.get("status") == 200:
            short = _shorter(query)
            if short and short.lower() != query.lower():
                tried.append(short)
                more, info2 = _fetch(short, timeout)
                if len(more) > len(items):
                    items, info = more, info2
                    result["url"] = search_url(short)
        if info.get("status") != 200:
            result["error"] = f"HTTP {info.get('status')}"
            log.warning("Preisrecherche %s: Kleinanzeigen antwortet mit HTTP %s", tried, info.get("status"))
            return result
        result["ok"] = True
        result["prices"] = [i["price"] for i in items]
        result["examples"] = items
        if items:
            log.info("Preisrecherche %s: %d Angebote mit Preis gefunden", tried, len(items))
        else:
            result["error"] = "keine Angebote erkannt"
            log.warning("Preisrecherche %s: keine Angebote erkannt (Seite %d Zeichen, %d Anzeigen-Links, "
                        "„keine Ergebnisse“: %s)", tried, info.get("len", 0), info.get("ad_links", 0),
                        info.get("no_results"))
    except Exception as e:  # noqa: BLE001
        result["error"] = str(e)
        log.warning("Preisrecherche fehlgeschlagen: %s", e)
    return result


def _nice(value: float) -> int:
    if value <= 20:
        return max(1, round(value))
    if value <= 100:
        return int(round(value / 5) * 5)
    if value <= 1000:
        return int(round(value / 10) * 10)
    return int(round(value / 50) * 50)


def summarize(research_result: dict, ai_low: int, ai_high: int) -> dict:
    """Build the price proposal. Uses comparable offers if there are at least 3, else the AI estimate."""
    prices = sorted(research_result.get("prices") or [])
    if len(prices) >= 3:
        med = statistics.median(prices)
        kept = [p for p in prices if 0.4 * med <= p <= 2.5 * med]  # drop obvious outliers (Zubehör, Tippfehler)
        if len(kept) >= 3:
            q = statistics.quantiles(kept, n=4)
            med = statistics.median(kept)
            examples = [e for e in research_result["examples"] if e["price"] in kept]
            examples.sort(key=lambda e: abs(e["price"] - med))
            return {
                "source": "vergleich",
                "price": _nice(med),
                "low": int(q[0]),
                "high": int(q[2]),
                "count": len(kept),
                "examples": examples[:3],
                "url": research_result.get("url", ""),
            }
    mid = (ai_low + ai_high) / 2 if (ai_low or ai_high) else 0
    return {
        "source": "schaetzung",
        "price": _nice(mid) if mid else 0,
        "low": ai_low,
        "high": ai_high,
        "count": 0,
        "examples": [],
        "url": research_result.get("url", ""),
        "error": research_result.get("error", ""),
    }
