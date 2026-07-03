#!/usr/bin/env python3
"""
Lead Generation Bot
====================
Searches for business leads across a list of regions and keywords, either
via the Google Places API (if an API key is configured) or by scraping
public business directories with Playwright, and saves the results to a
timestamped CSV file. Optionally posts a summary to Telegram.

Usage:
    pip install playwright requests
    python -m playwright install chromium
    python leadbot.py

Configuration is read from config.txt in the same directory as this script.
"""

import csv
import random
import re
import sys
import time
import traceback
import urllib.parse
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import requests

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT_AVAILABLE = True
except ImportError:
    PLAYWRIGHT_AVAILABLE = False

CONFIG_PATH = Path(__file__).resolve().with_name("config.txt")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36 Edg/122.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
]

COUNTRY_CITY_KEYWORDS = {
    "Turkey": ["istanbul", "ankara", "izmir", "bursa", "antalya", "adana", "gaziantep", "konya", "turkiye", "turkey"],
    "Saudi Arabia": ["riyadh", "jeddah", "mecca", "makkah", "medina", "dammam", "khobar", "taif", "saudi"],
    "Iraq": ["baghdad", "basra", "erbil", "mosul", "najaf", "karbala", "iraq"],
    "USA": [
        "new york", "los angeles", "chicago", "houston", "phoenix", "philadelphia",
        "san antonio", "san diego", "dallas", "austin", "san jose", "miami",
        "usa", "united states", "america",
    ],
}

GOOGLE_GEOCODE_URL = "https://maps.googleapis.com/maps/api/geocode/json"
GOOGLE_TEXTSEARCH_URL = "https://maps.googleapis.com/maps/api/place/textsearch/json"
GOOGLE_DETAILS_URL = "https://maps.googleapis.com/maps/api/place/details/json"

CSV_FIELDS = [
    "business_name", "phone", "website", "address",
    "rating", "review_count", "source", "region", "keyword",
]


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class Lead:
    business_name: str = ""
    phone: str = ""
    website: str = ""
    address: str = ""
    rating: str = ""
    review_count: str = ""
    source: str = ""
    region: str = ""
    keyword: str = ""

    def dedup_key(self):
        phone_digits = re.sub(r"\D", "", self.phone or "")
        site = (self.website or "").strip().lower()
        site = re.sub(r"^https?://", "", site)
        site = re.sub(r"^www\.", "", site).rstrip("/")
        return (self.business_name.strip().lower(), phone_digits, site)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def load_config(path: Path) -> dict:
    config = {
        "regions": [],
        "keywords": [],
        "google_api_key": "",
        "telegram_bot_token": "",
        "telegram_chat_id": "",
    }

    if not path.exists():
        print(f"[CONFIG] ERROR: config file not found at {path}")
        sys.exit(1)

    with path.open("r", encoding="utf-8-sig") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip().lower()
            value = value.strip()
            if key in ("regions", "keywords"):
                config[key] = [v.strip() for v in value.split(",") if v.strip()]
            elif key in config:
                config[key] = value

    if not config["regions"]:
        print("[CONFIG] ERROR: no regions specified in config.txt")
        sys.exit(1)
    if not config["keywords"]:
        print("[CONFIG] ERROR: no keywords specified in config.txt")
        sys.exit(1)

    return config


def detect_country(region: str) -> str:
    r = region.strip().lower()
    for country, city_keywords in COUNTRY_CITY_KEYWORDS.items():
        for city in city_keywords:
            if city in r:
                return country
    return "unknown"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def random_delay(low=2.0, high=5.0):
    time.sleep(random.uniform(low, high))


def safe_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as e:
        print(f"[ERROR] {fn.__name__} crashed: {e}")
        traceback.print_exc()
        return []


def dedupe_leads(leads):
    seen = set()
    unique = []
    for lead in leads:
        if not lead.business_name.strip():
            continue
        key = lead.dedup_key()
        if key in seen:
            continue
        seen.add(key)
        unique.append(lead)
    return unique


def write_csv(leads, filename):
    with open(filename, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for lead in leads:
            writer.writerow({
                "business_name": lead.business_name,
                "phone": lead.phone,
                "website": lead.website,
                "address": lead.address,
                "rating": lead.rating,
                "review_count": lead.review_count,
                "source": lead.source,
                "region": lead.region,
                "keyword": lead.keyword,
            })


# ---------------------------------------------------------------------------
# Google Places API mode
# ---------------------------------------------------------------------------

def geocode_region(region, api_key):
    try:
        resp = requests.get(GOOGLE_GEOCODE_URL, params={"address": region, "key": api_key}, timeout=15)
        data = resp.json()
        if data.get("status") != "OK" or not data.get("results"):
            print(f"[GOOGLE] Geocoding failed for '{region}': {data.get('status')}")
            return None
        loc = data["results"][0]["geometry"]["location"]
        return loc["lat"], loc["lng"]
    except Exception as e:
        print(f"[GOOGLE] Geocoding error for '{region}': {e}")
        return None


def google_place_details(place_id, api_key):
    try:
        resp = requests.get(GOOGLE_DETAILS_URL, params={
            "place_id": place_id,
            "fields": "formatted_phone_number,international_phone_number,website",
            "key": api_key,
        }, timeout=15)
        data = resp.json()
        if data.get("status") != "OK":
            return "", ""
        result = data.get("result", {})
        phone = result.get("formatted_phone_number") or result.get("international_phone_number") or ""
        website = result.get("website", "")
        return phone, website
    except Exception as e:
        print(f"[GOOGLE] Place details error: {e}")
        return "", ""


def google_places_search(region, keyword, api_key, max_results=20):
    leads = []
    coords = geocode_region(region, api_key)
    if not coords:
        return leads
    lat, lng = coords

    query = f"{keyword} in {region}"
    params = {"query": query, "location": f"{lat},{lng}", "radius": 50000, "key": api_key}

    page_count = 0
    next_token = None
    while page_count < 3 and len(leads) < max_results:
        try:
            if next_token:
                time.sleep(2)  # next_page_token needs a short delay before it becomes valid
                resp = requests.get(GOOGLE_TEXTSEARCH_URL, params={"pagetoken": next_token, "key": api_key}, timeout=15)
            else:
                resp = requests.get(GOOGLE_TEXTSEARCH_URL, params=params, timeout=15)
            data = resp.json()
        except Exception as e:
            print(f"[GOOGLE] Text search error for '{query}': {e}")
            break

        status = data.get("status")
        if status not in ("OK", "ZERO_RESULTS"):
            print(f"[GOOGLE] Text search failed for '{query}': {status} - {data.get('error_message', '')}")
            break

        for result in data.get("results", []):
            if len(leads) >= max_results:
                break
            try:
                name = result.get("name", "")
                if not name:
                    continue
                place_id = result.get("place_id")
                phone, website = ("", "")
                if place_id:
                    phone, website = google_place_details(place_id, api_key)
                leads.append(Lead(
                    business_name=name,
                    phone=phone,
                    website=website,
                    address=result.get("formatted_address", ""),
                    rating=str(result.get("rating", "")),
                    review_count=str(result.get("user_ratings_total", "")),
                    source="Google Places API",
                    region=region,
                    keyword=keyword,
                ))
            except Exception as e:
                print(f"[GOOGLE] Failed to parse a result: {e}")
                continue

        next_token = data.get("next_page_token")
        page_count += 1
        if not next_token:
            break

    return leads


# ---------------------------------------------------------------------------
# Playwright scraping mode
# ---------------------------------------------------------------------------

def new_context(browser):
    return browser.new_context(
        user_agent=random.choice(USER_AGENTS),
        viewport={"width": 1280, "height": 900},
        locale="en-US",
    )


def first_match_text(root, selectors):
    for sel in selectors:
        try:
            el = root.query_selector(sel)
            if el:
                text = el.inner_text().strip()
                if text:
                    return text
        except Exception:
            continue
    return ""


def first_match_attr(root, selectors, attr):
    for sel in selectors:
        try:
            el = root.query_selector(sel)
            if el:
                val = el.get_attribute(attr)
                if val:
                    return val
        except Exception:
            continue
    return ""


def find_cards(page, selectors):
    for sel in selectors:
        try:
            found = page.query_selector_all(sel)
            if found:
                return found
        except Exception:
            continue
    return []


# --- Yelp (USA) -------------------------------------------------------------

def fetch_yelp_detail(context, detail_url):
    phone, website = "", ""
    detail_page = None
    try:
        detail_page = context.new_page()
        detail_page.goto(detail_url, timeout=20000, wait_until="domcontentloaded")
        detail_page.wait_for_timeout(int(random.uniform(800, 1500)))

        for sel in ["p.css-1p9ibgf", "span.css-1clr7wc", "p[class*='phone']"]:
            el = detail_page.query_selector(sel)
            if el:
                text = el.inner_text().strip()
                if re.search(r"\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}", text):
                    phone = text
                    break

        website = first_match_attr(detail_page, ["a[href*='biz_redir']", "a[href*='/adredir']"], "href")
    except Exception as e:
        print(f"[YELP] Failed to fetch detail page {detail_url}: {e}")
    finally:
        if detail_page:
            try:
                detail_page.close()
            except Exception:
                pass
    return phone, website


def scrape_yelp(browser, region, keyword, max_results=20):
    leads = []
    url = f"https://www.yelp.com/search?find_desc={urllib.parse.quote(keyword)}&find_loc={urllib.parse.quote(region)}"
    context = new_context(browser)
    page = context.new_page()
    try:
        page.goto(url, timeout=30000, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)

        cards = find_cards(page, [
            "div[data-testid='serp-ia-card']",
            "div.container__09f24__mpR8_",
            "li div[data-testid]",
        ])
        if not cards:
            print(f"[YELP] No result cards found for '{keyword}' in '{region}' (layout may have changed)")

        for card in cards[:max_results]:
            try:
                name = first_match_text(card, ["a[data-analytics-label='biz-name']", "h3 a", "a.css-19v1rkv"])
                if not name:
                    continue
                detail_href = first_match_attr(card, ["a[data-analytics-label='biz-name']", "h3 a"], "href")
                address = first_match_text(card, ["address", "p[data-testid='address']", "span.css-usjhhz"]).replace("\n", ", ")

                rating = ""
                rating_el = card.query_selector("span[aria-label*='star rating']") or card.query_selector("div[aria-label*='star rating']")
                if rating_el:
                    label = rating_el.get_attribute("aria-label") or ""
                    m = re.search(r"([\d.]+)\s*star", label)
                    if m:
                        rating = m.group(1)

                review_count = ""
                review_text = first_match_text(card, ["span.css-chan6m", "span[data-testid='review-count']"])
                m = re.search(r"\d+", review_text)
                if m:
                    review_count = m.group(0)

                phone, website = "", ""
                if detail_href:
                    detail_url = detail_href if detail_href.startswith("http") else f"https://www.yelp.com{detail_href}"
                    phone, website = fetch_yelp_detail(context, detail_url)

                leads.append(Lead(
                    business_name=name, phone=phone, website=website, address=address,
                    rating=rating, review_count=review_count,
                    source="Yelp", region=region, keyword=keyword,
                ))
            except Exception as e:
                print(f"[YELP] Failed to parse a result card: {e}")
                continue
    except Exception as e:
        print(f"[YELP] Search failed for '{keyword}' in '{region}': {e}")
    finally:
        context.close()
    return leads


# --- OpenSooq (Saudi Arabia / Iraq) -----------------------------------------

def scrape_opensooq(browser, region, keyword, country, max_results=20):
    leads = []
    domain = "sa.opensooq.com" if country == "Saudi Arabia" else "iq.opensooq.com"
    query = f"{keyword} {region}"
    url = f"https://{domain}/en/search?q={urllib.parse.quote(query)}"
    context = new_context(browser)
    page = context.new_page()
    try:
        page.goto(url, timeout=30000, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)

        cards = find_cards(page, [
            "div[data-testid='post-card']",
            "div.postListItemData",
            "a.postListItem",
        ])
        if not cards:
            print(f"[OPENSOOQ] No result cards found for '{keyword}' in '{region}' (layout may have changed)")

        for card in cards[:max_results]:
            try:
                name = first_match_text(card, ["h2", "h3", "p.postTitle", "span.title"])
                if not name:
                    continue
                address = first_match_text(card, ["span.location", "p.postLocation", "div.location"]) or region

                phone = ""
                try:
                    reveal_btn = card.query_selector("button:has-text('Show')") or card.query_selector("span.showPhone")
                    if reveal_btn:
                        reveal_btn.click()
                        page.wait_for_timeout(800)
                        phone = first_match_text(card, ["span.phoneNumber", "a[href^='tel:']"])
                        if not phone:
                            phone = first_match_attr(card, ["a[href^='tel:']"], "href").replace("tel:", "")
                except Exception:
                    pass

                leads.append(Lead(
                    business_name=name, phone=phone, website="", address=address,
                    rating="", review_count="",
                    source="OpenSooq", region=region, keyword=keyword,
                ))
            except Exception as e:
                print(f"[OPENSOOQ] Failed to parse a result card: {e}")
                continue
    except Exception as e:
        print(f"[OPENSOOQ] Search failed for '{keyword}' in '{region}': {e}")
    finally:
        context.close()
    return leads


# --- Turkish business directory (Turkey) ------------------------------------

def scrape_turkish_directory(browser, region, keyword, max_results=20):
    leads = []
    query = f"{keyword} {region}"
    url = f"https://www.firma.com.tr/arama?q={urllib.parse.quote(query)}"
    context = new_context(browser)
    page = context.new_page()
    try:
        page.goto(url, timeout=30000, wait_until="domcontentloaded")
        page.wait_for_timeout(2000)

        cards = find_cards(page, [
            "div.company-item",
            "div.firma-card",
            "li.search-result-item",
            "div.result-item",
        ])
        if not cards:
            print(f"[TURKISH DIRECTORY] No result cards found for '{keyword}' in '{region}' (layout may have changed or site unavailable)")

        for card in cards[:max_results]:
            try:
                name = first_match_text(card, ["h2 a", "h3 a", "a.company-name", "a.firma-adi"])
                if not name:
                    continue
                phone = first_match_text(card, ["span.phone", "div.telefon"])
                if not phone:
                    phone = first_match_attr(card, ["a[href^='tel:']"], "href").replace("tel:", "")
                website = first_match_attr(card, ["a.website", "a[href^='http']:not([href*='firma.com.tr'])"], "href")
                address = first_match_text(card, ["span.address", "div.adres", "p.adres"])

                leads.append(Lead(
                    business_name=name, phone=phone, website=website, address=address,
                    rating="", review_count="",
                    source="Turkish Directory", region=region, keyword=keyword,
                ))
            except Exception as e:
                print(f"[TURKISH DIRECTORY] Failed to parse a result card: {e}")
                continue
    except Exception as e:
        print(f"[TURKISH DIRECTORY] Search failed for '{keyword}' in '{region}': {e}")
    finally:
        context.close()
    return leads


# --- Google Maps (fallback / unknown country) -------------------------------

def scrape_google_maps(browser, region, keyword, max_results=20):
    leads = []
    query = f"{keyword} in {region}"
    url = f"https://www.google.com/maps/search/{urllib.parse.quote(query)}/"
    context = new_context(browser)
    page = context.new_page()
    try:
        page.goto(url, timeout=30000, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)

        for consent_sel in ["button:has-text('Accept all')", "button:has-text('I agree')"]:
            try:
                btn = page.query_selector(consent_sel)
                if btn:
                    btn.click()
                    page.wait_for_timeout(1000)
                    break
            except Exception:
                pass

        feed_selector = "div[role='feed']"
        try:
            page.wait_for_selector(feed_selector, timeout=15000)
        except Exception:
            print(f"[GOOGLE MAPS] Results feed not found for '{query}' (layout may have changed)")
            return leads

        # Google Maps lazy-loads results as the feed panel is scrolled.
        for _ in range(6):
            try:
                page.eval_on_selector(feed_selector, "el => el.scrollBy(0, 2000)")
            except Exception:
                pass
            page.wait_for_timeout(1200)

        cards = page.query_selector_all("a.hfpxzc")
        if not cards:
            cards = find_cards(page, [f"{feed_selector} > div > div[jsaction]"])

        seen_names = set()
        count = 0
        for card in cards:
            if count >= max_results:
                break
            try:
                name = card.get_attribute("aria-label") or first_match_text(card, ["div.fontHeadlineSmall"])
                if not name or name in seen_names:
                    continue
                seen_names.add(name)

                card.click()
                page.wait_for_timeout(int(random.uniform(1500, 2500)))

                rating = first_match_text(page, ["div.F7nice span[aria-hidden='true']"])

                review_count = ""
                review_el = page.query_selector("div.F7nice span[aria-label*='review']")
                if review_el:
                    m = re.search(r"\d+", review_el.inner_text().replace(",", ""))
                    if m:
                        review_count = m.group(0)

                phone = first_match_text(page, ["button[data-item-id^='phone'] div.fontBodyMedium"])
                website = first_match_attr(page, ["a[data-item-id='authority']"], "href")
                address = first_match_text(page, ["button[data-item-id='address'] div.fontBodyMedium"])

                leads.append(Lead(
                    business_name=name, phone=phone, website=website, address=address,
                    rating=rating, review_count=review_count,
                    source="Google Maps", region=region, keyword=keyword,
                ))
                count += 1
            except Exception as e:
                print(f"[GOOGLE MAPS] Failed to parse a result: {e}")
                continue
    except Exception as e:
        print(f"[GOOGLE MAPS] Search failed for '{query}': {e}")
    finally:
        context.close()
    return leads


# --- Dispatch ----------------------------------------------------------------

def search_region_keyword_scrape(browser, region, keyword, country):
    max_results = random.randint(15, 25)

    if country == "USA":
        source_name = "Yelp"
        leads = safe_call(scrape_yelp, browser, region, keyword, max_results)
    elif country in ("Saudi Arabia", "Iraq"):
        source_name = "OpenSooq"
        leads = safe_call(scrape_opensooq, browser, region, keyword, country, max_results)
    elif country == "Turkey":
        source_name = "Turkish Directory"
        leads = safe_call(scrape_turkish_directory, browser, region, keyword, max_results)
    else:
        source_name = "Google Maps"
        leads = safe_call(scrape_google_maps, browser, region, keyword, max_results)

    if not leads and source_name != "Google Maps":
        print(f"  [FALLBACK] {source_name} returned no results, falling back to Google Maps...")
        random_delay(1, 2)
        source_name = "Google Maps"
        leads = safe_call(scrape_google_maps, browser, region, keyword, max_results)

    return source_name, leads


# ---------------------------------------------------------------------------
# Telegram summary
# ---------------------------------------------------------------------------

def send_telegram_summary(config, unique_leads, filename, region_order):
    token = config.get("telegram_bot_token", "").strip()
    chat_id = config.get("telegram_chat_id", "").strip()
    if not token or not chat_id:
        return

    try:
        by_region = {}
        for lead in unique_leads:
            by_region.setdefault(lead.region, []).append(lead)

        lines = [
            "Lead Generation Bot - Run Summary",
            f"Total unique leads: {len(unique_leads)}",
            "",
        ]
        for region in region_order:
            region_leads = by_region.get(region, [])
            lines.append(f"{region}: {len(region_leads)} leads")
            for lead in region_leads[:5]:
                contact = lead.phone or lead.website or "no contact info"
                lines.append(f"  - {lead.business_name} ({contact})")
            lines.append("")
        lines.append(f"File: {filename}")

        text = "\n".join(lines)
        if len(text) > 4000:
            text = text[:4000] + "\n... (truncated)"

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        resp = requests.post(url, data={"chat_id": chat_id, "text": text}, timeout=15)
        if resp.status_code == 200:
            print("[TELEGRAM] Summary sent successfully.")
        else:
            print(f"[TELEGRAM] Failed to send message: {resp.status_code} {resp.text}")
    except Exception as e:
        print(f"[TELEGRAM] Error sending summary: {e}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    print("=" * 60)
    print("Lead Generation Bot")
    print("=" * 60)

    config = load_config(CONFIG_PATH)
    regions = config["regions"]
    keywords = config["keywords"]
    google_api_key = config.get("google_api_key", "").strip()

    use_google_api = bool(google_api_key)
    if use_google_api:
        print("[MODE] Using Google Places API")
    else:
        print("[MODE] No Google API key configured - using web scraping (Playwright)")
        if not PLAYWRIGHT_AVAILABLE:
            print("[ERROR] Playwright is not installed. Install it with:")
            print("  pip install playwright requests")
            print("  python -m playwright install chromium")
            sys.exit(1)

    all_leads = []
    browser = None
    pw_ctx = None

    try:
        if not use_google_api:
            pw_ctx = sync_playwright().start()
            browser = pw_ctx.chromium.launch(headless=True)

        for region in regions:
            country = detect_country(region)
            print(f"\n[REGION] {region} (detected country: {country})")

            for keyword in keywords:
                try:
                    if use_google_api:
                        print(f"  [SEARCH] '{keyword}' in '{region}' via Google Places API...")
                        source_name = "Google Places API"
                        leads = safe_call(google_places_search, region, keyword, google_api_key, random.randint(15, 25))
                    else:
                        print(f"  [SEARCH] '{keyword}' in '{region}'...")
                        source_name, leads = search_region_keyword_scrape(browser, region, keyword, country)

                    print(f"  [RESULT] {source_name}: {len(leads)} leads found")
                    all_leads.extend(leads)
                except Exception as e:
                    print(f"  [ERROR] Search failed for '{keyword}' in '{region}': {e}")
                    traceback.print_exc()

                random_delay(2, 5)
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if pw_ctx:
            try:
                pw_ctx.stop()
            except Exception:
                pass

    unique_leads = dedupe_leads(all_leads)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    filename = f"leads_{timestamp}.csv"

    try:
        write_csv(unique_leads, filename)
        print(f"\n[CSV] Saved {len(unique_leads)} unique leads to {filename}")
    except Exception as e:
        print(f"[ERROR] Failed to write CSV: {e}")

    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    print(f"Total raw results: {len(all_leads)}")
    print(f"Total unique leads: {len(unique_leads)}")
    by_region = {}
    for lead in unique_leads:
        by_region.setdefault(lead.region, []).append(lead)
    for region in regions:
        print(f"  {region}: {len(by_region.get(region, []))} leads")
    print("=" * 60)

    send_telegram_summary(config, unique_leads, filename, regions)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[STOPPED] Interrupted by user.")
        sys.exit(1)
    except Exception as e:
        print(f"\n[FATAL ERROR] {e}")
        traceback.print_exc()
        sys.exit(1)
