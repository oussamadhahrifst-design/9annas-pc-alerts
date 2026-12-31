import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright

SEARCH_URL = "https://9annas.tn/search/pc"
SEEN_FILE = Path("seen_items.json")
TIMEOUT = 45000
PRICE_RE = re.compile(r"\b\d[\d\s.,]*\s*(?:DT|TND)\b", re.I)
GRAND_TUNIS_RE = re.compile(r"\b(?:tunis|ariana|ben\s+arous|manouba|la\s+marsa|carthage|sidi\s+bou\s+said|gammarth|le\s+kram|la\s+goulette|le\s+bardo|la\s+soukra|mnihla|raoued|ettadhamen|ezzahra|rades|megrine|mornag|hammam\s+lif|hammam\s+chott|bou\s+mhel|fouchana|den\s+den|oued\s+ellil|douar\s+hicher)\b", re.I)
SKIP_PATHS = (
    "/search", "/category", "/categories", "/page", "/login",
    "/register", "/contact", "/about", "/privacy", "/terms",
    "/assets", "/static", "/api", "/auth",
)


def clean_text(value):
    return " ".join((value or "").split())


def load_seen():
    if not SEEN_FILE.exists():
        return None
    try:
        data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
        return set(data) if isinstance(data, list) else set()
    except (json.JSONDecodeError, OSError):
        return set()


def save_seen(items):
    SEEN_FILE.write_text(json.dumps(sorted(items), ensure_ascii=False, indent=2), encoding="utf-8")



def load_seen_file(path):
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return set(data) if isinstance(data, list) else set()
    except (json.JSONDecodeError, OSError):
        return set()


def save_seen_file(path, items):
    path.write_text(json.dumps(sorted(items), ensure_ascii=False, indent=2), encoding="utf-8")


def is_listing_url(url):
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or parsed.netloc.lower() not in ("9annas.tn", "www.9annas.tn"):
        return False
    path = parsed.path.rstrip("/").lower()
    if len(path.strip("/")) < 3 or any(path == p or path.startswith(p + "/") for p in SKIP_PATHS):
        return False
    return True


def scrape_listings():
    # Render the page in Chromium so client-side JavaScript can populate results.
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(
            user_agent="Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            locale="fr-FR",
        )
        try:
            response = page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=TIMEOUT)
            page.wait_for_timeout(7000)
            # Allow lazy-loaded cards to appear further down the results.
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            page.wait_for_timeout(2000)
            html = page.content()
            status = response.status if response else "unknown"
            final_url = page.url
            page_title = clean_text(page.title())
        finally:
            browser.close()

    soup = BeautifulSoup(html, "html.parser")
    found = {}
    for anchor in soup.select("a[href]"):
        href = (anchor.get("href") or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        url = urljoin(final_url, href).split("#", 1)[0]
        if not is_listing_url(url):
            continue

        # The clickable image may have no text; inspect its nearest card-like ancestors.
        card = anchor
        best = anchor
        for _ in range(5):
            parent = card.parent
            if not getattr(parent, "get", None):
                break
            card = parent
            text = clean_text(card.get_text(" ", strip=True))
            if len(text) >= 8:
                best = card
            if len(text) > 20 and PRICE_RE.search(text):
                break

        # Keep only genuine ad cards from the /search/pc results.
        # Navigation/category links elsewhere on the page are not listings.
        card_text = clean_text(best.get_text(" ", strip=True))
        if not PRICE_RE.search(card_text):
            continue
        # Keep only listings whose displayed location belongs to Greater Tunis.
        if not GRAND_TUNIS_RE.search(card_text):
            continue

        title = ""
        for node in [anchor, best]:
            for selector in ("h1", "h2", "h3", "h4", "[class*=title]", "[class*=name]"):
                heading = node.select_one(selector)
                if heading:
                    candidate = clean_text(heading.get_text(" ", strip=True))
                    if 4 <= len(candidate) <= 180:
                        title = candidate
                        break
            if title:
                break

        if not title:
            title = clean_text(anchor.get("aria-label") or anchor.get("title") or anchor.get_text(" ", strip=True))
        if not title:
            title = clean_text(best.get_text(" ", strip=True))[:180]
        if 4 <= len(title) <= 180:
            found[url] = title

    print(f"Browser page status: {status}; final URL: {final_url}")
    print(f"Page title: {page_title}; rendered HTML: {len(html)} bytes")
    print(f"Rendered listing links detected: {len(found)}")
    if not found:
        print("Rendered page text:", clean_text(soup.get_text(" ", strip=True))[:700])
        raise RuntimeError("No listing links found in rendered page. Site layout, access protection, or URL structure needs inspection; empty baseline was not saved.")
    return found



def telegram_send(token, chat_id, message):
    response = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat_id, "text": message, "disable_web_page_preview": False},
        timeout=30,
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

    if os.environ.get("SEND_TEST_DIGEST", "").lower() == "true":
        lines = ["🧪 TEST — annonces PC Grand Tunis (9annas)", ""]
        for index, (url, title) in enumerate(sorted(listings.items()), start=1):
            lines.append(f"{index}. {title}\n{url}")
        if not listings:
            lines.append("Aucune annonce détectée.")
        chunks = []
        current_chunk = ""
        for line in lines:
            candidate = f"{current_chunk}\n\n{line}" if current_chunk else line
            if len(candidate) > 3800 and current_chunk:
                chunks.append(current_chunk)
                current_chunk = line
            else:
                current_chunk = candidate
        if current_chunk:
            chunks.append(current_chunk)
        for chunk in chunks:
            telegram_send(token, chat_id, chunk)
        print(f"Test digest sent: {len(listings)} 9annas Grand Tunis listings.")
        return

    if not listings:
        print("9annas Grand Tunis: no matching listings; existing history unchanged.")
        return
    previous = load_seen_file(SEEN_FILE)
    current_urls = set(listings)
    if previous is None:
        save_seen_file(SEEN_FILE, current_urls)
        print(f"9annas Grand Tunis: baseline saved ({len(current_urls)} listings); no alerts sent.")
        return
    new_urls = current_urls - previous
    for url in sorted(new_urls):
        telegram_send(token, chat_id, f"🆕 Nouvelle annonce PC — 9annas Grand Tunis\n\n{listings[url]}\n{url}")
        print(f"Alert sent (9annas Grand Tunis): {listings[url]}")
    save_seen_file(SEEN_FILE, previous | current_urls)
    print(f"9annas Grand Tunis: checked {len(current_urls)} listings; {len(new_urls)} new.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
