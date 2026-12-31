import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

SEARCH_URL = "https://9annas.tn/search/pc"
SEEN_FILE = Path("seen_items.json")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; 9annas-pc-alerts/1.0)"
}
TIMEOUT = 30


def load_seen():
    if not SEEN_FILE.exists():
        return None
    try:
        return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, OSError):
        return set()


def save_seen(items):
    SEEN_FILE.write_text(
        json.dumps(sorted(items), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def scrape_listings():
    response = requests.get(SEARCH_URL, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    found = {}
    for link in soup.select("a[href]"):
        href = link.get("href", "").strip()
        title = " ".join(link.get_text(" ", strip=True).split())
        if not href or not title:
            continue

        absolute_url = urljoin(SEARCH_URL, href).split("#", 1)[0]
        if "9annas.tn" not in absolute_url:
            continue
        if absolute_url.rstrip("/") == SEARCH_URL.rstrip("/"):
            continue
        if re.search(r"/(search|category|page)/", absolute_url):
            continue
        if len(title) < 5:
            continue

        # Keep only links that look like individual listing pages.
        if absolute_url.rstrip("/") not in (SEARCH_URL.rstrip("/"),):
            found[absolute_url] = title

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
        telegram_send(token, chat_id, f"🆕 Nouvelle annonce PC sur 9annas\n\n{title}\n{url}")
        print(f"Alert sent: {title}")

    save_seen(previous | current_urls)
    print(f"Checked {len(current_urls)} listings; {len(new_urls)} new.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise
