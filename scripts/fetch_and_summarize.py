import datetime
import hashlib
import json
import os
import re
import time
import urllib.parse
import feedparser
import requests

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
SOURCES_PATH = os.path.join(ROOT_DIR, "config", "sources.json")
DATA_DIR = os.path.join(ROOT_DIR, "docs", "data")
HISTORY_DIR = os.path.join(DATA_DIR, "history")
CITIES_DIR = os.path.join(DATA_DIR, "cities")


def now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def is_source_active(src: dict, today_str: str) -> bool:
    if src.get("enabled") is False:
        return False
    snooze_until = src.get("snooze_until")
    if snooze_until and str(snooze_until) >= today_str:
        return False
    return True


def clean_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = text.replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", text).strip()


def make_id(url: str, title: str) -> str:
    raw = (url or title or "").strip().encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def load_sources() -> list[dict]:
    if not os.path.exists(SOURCES_PATH):
        return []
    with open(SOURCES_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data.get("sources", [])


def build_dynamic_city_sources(city_query: str) -> list[dict]:
    city = (city_query or "").strip()
    if not city:
        return []
    q = urllib.parse.quote_plus(f"{city} news")
    return [
        {
            "id": f"gnews-city-{hashlib.md5(city.lower().encode()).hexdigest()[:8]}",
            "name": f"Google News ({city})",
            "type": "web",
            "country": "LOCAL",
            "region": "Local",
            "city": city,
            "language": "en",
            "topic": "World",
            "url": f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en",
            "enabled": True,
            "snooze_until": None,
        }
    ]


def summarize_with_mistral(title: str, summary: str, lang: str) -> tuple[str, bool]:
    api_key = os.getenv("LLM_API_KEY", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "https://api.mistral.ai/v1").rstrip("/")
    model = os.getenv("LLM_MODEL", "mistral-small-latest").strip()

    if not api_key or lang in ("en", "fr"):
        return summary, False

    try:
        resp = requests.post(
            f"{base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "temperature": 0.2,
                "messages": [
                    {
                        "role": "system",
                        "content": "Translate the news summary into concise, natural French. Return only the French text.",
                    },
                    {
                        "role": "user",
                        "content": f"Title: {title}\nSummary: {summary}",
                    },
                ],
            },
            timeout=25,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        if content:
            return content, True
    except Exception as exc:
        print(f"[WARN] Mistral translation failed: {exc}")
    return summary, False


def fetch_feed(src: dict, max_items: int = 20) -> list[dict]:
    parsed = feedparser.parse(src["url"])
    items = []
    for entry in parsed.entries[:max_items]:
        title = clean_html(entry.get("title", ""))
        link = (entry.get("link") or "").strip()
        summary = clean_html(entry.get("summary") or entry.get("description") or "")
        if not title or not link:
            continue

        published = entry.get("published") or entry.get("updated") or ""
        published_ts = time.time()
        if getattr(entry, "published_parsed", None):
            published_ts = time.mktime(entry.published_parsed)

        lang = (src.get("language") or "en").lower()
        translated = False
        if os.getenv("ENABLE_TRANSLATION", "true").lower() == "true" and lang not in ("en", "fr"):
            summary, translated = summarize_with_mistral(title, summary, lang)

        topic = src.get("topic") or "World"
        items.append(
            {
                "id": make_id(link, title),
                "title": title,
                "summary": summary,
                "url": link,
                "source": src.get("name", src["id"]),
                "source_id": src["id"],
                "source_type": src.get("type", "web"),
                "country": src.get("country", "GLOBAL"),
                "region": src.get("region", "Global"),
                "city": src.get("city", ""),
                "language": lang,
                "translated": translated,
                "published": published,
                "published_ts": published_ts,
                "topic": topic,
                "topics": [topic],
            }
        )
    return items


def main() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(HISTORY_DIR, exist_ok=True)
    os.makedirs(CITIES_DIR, exist_ok=True)

    now = now_utc()
    today_str = now.strftime("%Y-%m-%d")

    sources = load_sources()
    sources.extend(build_dynamic_city_sources(os.getenv("LOCAL_CITY_QUERY", "")))

    active_sources = [s for s in sources if is_source_active(s, today_str)]
    seen_ids = set()
    all_items = []

    for src in active_sources:
        try:
            fetched = fetch_feed(src)
            for item in fetched:
                if item["id"] not in seen_ids:
                    seen_ids.add(item["id"])
                    all_items.append(item)
        except Exception as exc:
            print(f"[WARN] Source {src.get('id')} failed: {exc}")

    all_items.sort(key=lambda x: x.get("published_ts", 0), reverse=True)

    topics = sorted({t for item in all_items for t in item.get("topics", [])})
    regions = sorted({item["region"] for item in all_items if item.get("region")})
    cities = sorted({item["city"] for item in all_items if item.get("city")})

    payload = {
        "updated_at": now.isoformat(),
        "date": today_str,
        "total": len(all_items),
        "topics": topics,
        "regions": regions,
        "cities": cities,
        "sources_meta": [
            {
                "id": s["id"],
                "name": s["name"],
                "type": s.get("type", "web"),
                "country": s.get("country", "GLOBAL"),
                "region": s.get("region", "Global"),
                "city": s.get("city", ""),
                "active": is_source_active(s, today_str),
            }
            for s in sources
        ],
        "items": all_items,
    }

    latest_path = os.path.join(DATA_DIR, "latest.json")
    history_path = os.path.join(HISTORY_DIR, f"{today_str}.json")
    index_path = os.path.join(HISTORY_DIR, "index.json")

    with open(latest_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    with open(history_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    history_dates = []
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            history_dates = json.load(f)
    if today_str not in history_dates:
        history_dates.insert(0, today_str)
    history_dates = sorted(set(history_dates), reverse=True)
    with open(index_path, "w", encoding="utf-8") as f:
        json.dump(history_dates, f, ensure_ascii=False, indent=2)

    # 按城市导出分片文件，方便前端按 IP 城市快速加载
    by_city: dict[str, list[dict]] = {}
    for item in all_items:
        city = item.get("city")
        if city:
            by_city.setdefault(city, []).append(item)

    for city, c_items in by_city.items():
        slug = re.sub(r"[^a-z0-9]+", "-", city.lower()).strip("-")
        if not slug:
            continue
        with open(os.path.join(CITIES_DIR, f"{slug}.json"), "w", encoding="utf-8") as f:
            json.dump(
                {
                    "updated_at": now.isoformat(),
                    "city": city,
                    "total": len(c_items),
                    "items": c_items,
                },
                f,
                ensure_ascii=False,
                indent=2,
            )


if __name__ == "__main__":
    main()