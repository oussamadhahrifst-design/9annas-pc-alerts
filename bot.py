import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

SEARCH_URL = "https://9annas.tn/search/pc"
SEEN_FILE = Path("seen_items.json")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
}
TIMEOUT = 30
PRICE_RE = re.compile(r"\b\d[\d\s.,]*\s*(?:DT|TND)\b", re.I)
NAV_PATHS = {
    "", "/", "/search", "/login", "/register", "/contact",
    "/about", "/privacy", "/terms", "/mentions-legales",
}


def load_seen():
    if not SEEN_FILE.exists():
        return None
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return set(data) if isinstance(data, list) else set()
    except (json.JSONDecodeError, OSError):
        return set()


def save_seen(items):
    SEEN_FILE.write_text(
        json.dumps(sorted(items), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def clean_text(value):
    return " ".join((value or "").split())


def is_listing_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    if parsed.netloc.lower() not in ("9annas.tn", "www.9annas.tn"):
        return False
    path = parsed.path.rstrip("/").lower()
    if path in NAV_PATHS or path.startswith("/search/"):
        return False
    if any(path.startswith(prefix) for prefix in (
        "/category/", "/categories/", "/page/", "/assets/",
        "/static/", "/api/", "/auth/",
    )):
        return False
    return len(path.strip("/")) >= 3


def title_from_card(card, anchor):
    # Prefer visible listing headings; many result cards put the title outside the link.
    for selector in ("h1", "h2", "h3", "h4", "[class*=title]", "[class*=name]"):
        node = card.select_one(selector)
        if node:
            title = clean_text(node.get_text(" ", strip=True))
            if 4 <= len(title) <= 180:
                return title

    title = clean_text(anchor.get("aria-label") or anchor.get("title"))
    if 4 <= len(title) <= 180:
        return title

    title = clean_text(anchor.get_text(" ", strip=True))
    if 4 <= len(title) <= 180:
        return title

    # Last resort: use the first meaningful line of the card text.
    for line in card.get_text("\n", strip=True).splitlines():
        line = clean_text(line)
        if len(line) >= 5 and not PRICE_RE.search(line) and "livraison" not in line.lower():
            return line[:180]
    return ""


def scrape_listings():
    response = requests.get(SEARCH_URL, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    found = {}

    # First collect normal result-card links. Walk up a few levels because the
    # title and price are often siblings of the clickable image/link.
    for anchor in soup.select("a[href]"):
        href = (anchor.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:")):
            continue
        absolute_url = urljoin(response.url, href).split("#", 1)[0]
        if not is_listing_url(absolute_url):
            continue

        card = anchor
        best_card = anchor
        for _ in range(5):
            parent = card.parent
            if not getattr(parent, "get", None):
                break
            card = parent
            text = clean_text(card.get_text(" ", strip=True))
            if len(text) > 20 and (PRICE_RE.search(text) or re.search(r"depuis|livraison", text, re.I)):
                best_card = card
                break

        card_text = clean_text(best_card.get_text(" ", strip=True))
        if len(card_text) < 8:
            continue
        # Reject navigation links that happen to point to internal pages.
        if not (PRICE_RE.search(card_text) or re.search(r"depuis|livraison", card_text, re.I)):
            continue

        title = title_from_card(best_card, anchor)
        if title:
            found[absolute_url] = title

    # Fallback for pages that expose listing metadata as JSON-LD.
    if not found:
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.string or script.get_text())
            except (json.JSONDecodeError, TypeError):
                continue
            objects = data if isinstance(data, list) else [data]
            for obj in objects:
                if not isinstance(obj, dict):
                    continue
                candidates = obj.get("itemListElement", [])
                for item in candidates:
                    item = item.get("item", item) if isinstance(item, dict) else {}
                    if not isinstance(item, dict):
                        continue
                    url = urljoin(response.url, str(item.get("url", "")))
                    name = clean_text(item.get("name", ""))
                    if name and is_listing_url(url):
                        found[url] = name

    print(f"HTTP {response.status_code}; HTML size: {len(response.text)} bytes")
    print(f"Listing links detected: {len(found)}")
    if not found:
        print("Page title:", clean_text(soup.title.get_text()) if soup.title else "(missing)")
        print("Anchor count:", len(soup.select("a[href]")))
        print("Page text sample:", clean_text(soup.get_text(" ", strip=True))[:500])
        raise RuntimeError(
            "No listings were detected. Refusing to save an empty baseline; "
            "the site HTML may have changed or blocked the scraper."
        )
    return found


def telegram_send(token, chat_id, message):
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    response = requests.post(
        url,
        json={"chat_id": chat_id, "text": message, "disable_web_page_preview": False},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    data = response.json()
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API error: {data}")


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID secrets.")

    listings = scrape_listings()
    current_urls = set(listings)
    previous = load_seen()

    if previous is None:
        save_seen(current_urls)
        print(f"Baseline saved: {len(current_urls)} listings. No alerts sent.")
        return

    new_urls = current_urls - previous
    for url in sorted(new_urls):
        title = listings[url]
        telegram_send(
            token,
            chat_id,
            f"🆕 Nouvelle annonce PC sur 9annas\n\n{title}\n{url}",
        )
        print(f"Alert sent: {title}")

    save_seen(previous | current_urls)
    print(f"Checked {len(current_urls)} listings; {len(new_urls)} new.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
