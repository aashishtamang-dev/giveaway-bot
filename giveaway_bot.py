#!/usr/bin/env python3
"""
Atsumaru giveaway -> Discord bot (free, runs on GitHub Actions).

Opens https://atsu.moe/social/community/giveaways in a headless browser,
finds giveaway posts, and posts each NEW one to a Discord channel with a
ping for the giveaway role. Each post is remembered by its ID, so it is
never posted twice.
"""

import json
import os
import re
import time
from datetime import datetime, timezone

import requests
from playwright.sync_api import sync_playwright

BASE = "https://atsu.moe"
LIST_URL = f"{BASE}/social/community/giveaways"
STATE_FILE = "seen_giveaways.json"
WEBHOOK_URL = os.environ.get("GIVEAWAY_WEBHOOK_URL", "")
ROLE_ID = os.environ.get("GIVEAWAY_ROLE_ID", "").strip()
UA = "Mozilla/5.0 (compatible; GiveawayBot/1.0)"
MAX_NEW_PER_RUN = 10          # safety cap so a bad run can't flood the channel


def load_seen():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                return json.load(f)  # {post_id: title}
        except Exception:
            return {}
    return {}


def save_seen(seen):
    with open(STATE_FILE, "w") as f:
        json.dump(seen, f, indent=1, sort_keys=True)


def fetch_giveaways():
    """Return a list of {id, url, title, description} for giveaways on the page."""
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(user_agent=UA, viewport={"width": 1280, "height": 900})
        page.goto(LIST_URL, wait_until="domcontentloaded", timeout=60000)

        # Wait for the giveaway list to render (it is loaded by JavaScript)
        try:
            page.wait_for_selector("a[href*='/social/post/']", timeout=30000)
        except Exception:
            print("Giveaway links did not appear within 30s")
        page.wait_for_timeout(3000)

        # Debug info so failed runs can be understood from the log
        print("Page title:", page.title())
        print("Page URL:", page.url)
        try:
            page.screenshot(path="debug_giveaways.png", full_page=True)
            with open("debug_giveaways.html", "w") as f:
                f.write(page.content())
        except Exception as e:
            print("Could not save debug files:", e)

        links = page.eval_on_selector_all(
            "a[href*='/social/post/']",
            "els => els.map(e => ({href: e.getAttribute('href'), title: e.innerText.trim()}))",
        )
        print("Post links found on page:", len(links))

        seen_ids = set()
        for item in links:
            post_id = item["href"].rstrip("/").split("/")[-1]
            title = " ".join(item["title"].split())
            if not post_id or not title or post_id in seen_ids:
                continue
            seen_ids.add(post_id)
            results.append({
                "id": post_id,
                "url": BASE + item["href"],
                "title": title[:256],
                "description": "",
            })

        # Read the body of each post for a short description
        for g in results[:MAX_NEW_PER_RUN]:
            try:
                page.goto(g["url"], wait_until="networkidle", timeout=60000)
                page.wait_for_timeout(1500)
                body = " ".join(page.inner_text("body").split())
                idx = body.find(g["title"])
                text = body[idx + len(g["title"]):] if idx >= 0 else body
                text = re.sub(r"\s+", " ", text).strip()
                g["description"] = text[:350] + ("\u2026" if len(text) > 350 else "")
            except Exception as e:
                print("Could not read post", g["id"], "->", e)

        browser.close()
    return results


def build_message(g):
    content = f"<@&{ROLE_ID}> New giveaway on Atsumaru!" if ROLE_ID else "New giveaway on Atsumaru!"
    embed = {
        "title": g["title"],
        "url": g["url"],
        "description": g["description"] or "Open the link to read the rules.",
        "color": 0xE91E63,
        "footer": {"text": "Atsumaru Giveaways"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    allowed = {"roles": [ROLE_ID]} if ROLE_ID else {"parse": []}
    return {"content": content, "allowed_mentions": allowed, "embeds": [embed]}


def send(payload):
    if not WEBHOOK_URL:
        print("GIVEAWAY_WEBHOOK_URL not set. Would post:", payload["embeds"][0]["title"])
        return
    r = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    if r.status_code == 429:
        time.sleep(float(r.json().get("retry_after", 5)) + 0.5)
        r = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    r.raise_for_status()


def main():
    seen = load_seen()
    giveaways = fetch_giveaways()
    print(f"Found {len(giveaways)} giveaway(s) on the page")

    new = [g for g in giveaways if g["id"] not in seen]
    print(f"{len(new)} new")

    for g in new[:MAX_NEW_PER_RUN]:
        try:
            send(build_message(g))
            seen[g["id"]] = g["title"]
            save_seen(seen)  # save after each success so nothing is posted twice
            print("Posted:", g["title"])
        except Exception as e:
            print("Failed:", g["title"], "->", e)
        time.sleep(2)

    save_seen(seen)


if __name__ == "__main__":
    main()
