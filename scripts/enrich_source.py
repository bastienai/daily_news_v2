import datetime as dt
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
for _p in (ROOT_DIR, SCRIPT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from d1_client import upsert_source_to_d1

EXT_PATH = os.path.join(ROOT_DIR, "config", "external_sources.json")

TOPIC_KEYWORDS = {
    "movies_tv": ["allocine", "imdb", "cinema", "film", "movie", "tv", "serie", "netflix"],
    "music": ["spotify", "billboard", "music", "musique", "album", "radio", "soundcloud"],
    "ai": ["openai", "anthropic", "huggingface", "llm", "ai", "ia"],
    "tech": ["verge", "techcrunch", "arstechnica", "01net", "numerama", "tech"],
    "finance": ["reuters", "bloomberg", "lesechos", "ft.com", "finance", "banque"],
    "stocks": ["yahoo", "marketwatch", "boursorama", "nasdaq", "bourse"],
    "travel": ["lonelyplanet", "skift", "voyage", "travel", "airline"],
    "food": ["michelin", "eater", "marmiton", "food", "gastronomie"],
    "shopping": ["dealabs", "wirecutter", "rtings", "deals"],
    "weather": ["meteo", "accuweather", "weather", "climat"],
}


def fetch_text(url: str, timeout: int = 10) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (compatible; DailyNewsEnricher/1.0)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def looks_like_feed(xml_text: str) -> bool:
    try:
        root = ET.fromstring(xml_text.encode("utf-8"))
        tag = root.tag.lower()
        return "rss" in tag or "feed" in tag or root.find(".//item") is not None
    except Exception:
        return False


def infer_topic(text: str, override: str) -> str:
    if override:
        return override.strip()
    low = text.lower()
    for topic, kws in TOPIC_KEYWORDS.items():
        if any(k in low for k in kws):
            return topic
    return "breaking"


def discover_from_url(raw_url: str) -> dict:
    if not raw_url.startswith(("http://", "https://")):
        raw_url = "https://" + raw_url
    parsed = urllib.parse.urlparse(raw_url)
    host = parsed.netloc.lower().removeprefix("www.")
    name = host
    feed_url = None
    try:
        body = fetch_text(raw_url)
        if looks_like_feed(body):
            feed_url = raw_url
        else:
            m = re.search(r"<title[^>]*>(.*?)</title>", body, re.I | re.S)
            if m:
                name = re.sub(r"\s+", " ", m.group(1)).strip()[:60] or host
            for lm in re.finditer(r'<link[^>]+rel=["\']alternate["\'][^>]*>', body, re.I):
                tag = lm.group(0)
                if any(k in tag.lower() for k in ("rss", "xml", "atom")):
                    hm = re.search(r'href=["\']([^"\']+)["\']', tag, re.I)
                    if hm:
                        feed_url = urllib.parse.urljoin(raw_url, hm.group(1))
                        break
    except Exception:
        pass
    return {"name": name, "host": host, "feed_url": feed_url}


def main() -> None:
    raw_input = (os.getenv("INPUT_RAW") or "").strip()
    if not raw_input:
        raise SystemExit("INPUT_RAW is required")
    topic_override = (os.getenv("INPUT_TOPIC") or "").strip()
    country = ((os.getenv("INPUT_COUNTRY") or "FR").strip() or "FR").upper()
    lang = "fr" if country == "FR" else "en"

    is_url = "." in raw_input and " " not in raw_input
    if is_url:
        info = discover_from_url(raw_input)
        name, host, feed_url = info["name"], info["host"], info["feed_url"]
        topic = infer_topic(f"{name} {host} {raw_input}", topic_override)
        fb_url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(f'site:{host}')}&hl={lang}&gl={country}&ceid={country}:{lang}"
        entry = {
            "id": "ext-" + hashlib.sha1(host.encode("utf-8")).hexdigest()[:10],
            "name": name,
            "type": "rss",
            "status": "active",
            "priority": 2,
            "topic": topic,
            "country": country,
            "region": "Europe",
            "lang": lang,
            "ttl_seconds": 7200,
            "max_items": 20,
            "url": feed_url or fb_url,
            "config": {"fallback": {"type": "rss", "url": fb_url}} if feed_url else {},
        }
    else:
        name = raw_input
        topic = infer_topic(name, topic_override)
        gnews_url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(f'\"{name}\"')}&hl={lang}&gl={country}&ceid={country}:{lang}"
        entry = {
            "id": "ext-" + hashlib.sha1(name.lower().encode("utf-8")).hexdigest()[:10],
            "name": name,
            "type": "rss",
            "status": "active",
            "priority": 3,
            "topic": topic,
            "country": country,
            "region": "Europe",
            "lang": lang,
            "ttl_seconds": 10800,
            "max_items": 20,
            "url": gnews_url,
            "config": {"kind": "app_or_brand"},
        }

    upsert_source_to_d1(entry)

    os.makedirs(os.path.dirname(EXT_PATH), exist_ok=True)
    data = {"version": 1, "sources": []}
    if os.path.exists(EXT_PATH):
        with open(EXT_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("sources", [])
    sources = [s for s in data["sources"] if s.get("id") != entry["id"]]
    entry["added_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sources.append(entry)
    data["sources"] = sources
    with open(EXT_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"[ENRICHED] id={entry['id']} name={name} topic={topic}")


if __name__ == "__main__":
    main()