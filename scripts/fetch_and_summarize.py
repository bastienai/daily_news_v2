import concurrent.futures
import datetime as dt
import hashlib
import html
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET

from geo_sources import (
    ROOT_DIR,
    build_dual_channel_plan,
    mark_source_result,
    save_dynamic_state,
)

SOURCES_PATH = os.path.join(ROOT_DIR, "config", "sources.json")
DATA_DIR = os.path.join(ROOT_DIR, "docs", "data")
HISTORY_DIR = os.path.join(DATA_DIR, "history")
CITIES_DIR = os.path.join(DATA_DIR, "cities")
LATEST_PATH = os.path.join(DATA_DIR, "latest.json")

MAX_TOTAL_ARTICLES = 300
HISTORY_MAX_DAYS = 7
REQUEST_TIMEOUT = 15

LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "").strip()


def load_static_sources() -> list[dict]:
    if not os.path.exists(SOURCES_PATH):
        return []
    with open(SOURCES_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    return data.get("sources", [])


def strip_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", " ", text or "")
    clean = html.unescape(clean)
    return re.sub(r"\s+", " ", clean).strip()


def article_fingerprint(item: dict) -> str:
    title = re.sub(r"\W+", "", (item.get("title") or "").lower())
    raw_url = item.get("url")
    url = (raw_url if isinstance(raw_url, str) else "").split("?")[0].lower()
    return hashlib.sha1(f"{url}|{title[:80]}".encode("utf-8")).hexdigest()[:16]


def fetch_rss_items(src: dict) -> list[dict]:
    req = urllib.request.Request(
        src["url"],
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; DailyNewsBot/2.0)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        raw = resp.read()

    root = ET.fromstring(raw)
    max_items = int(src.get("max_items", 20))
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    results: list[dict] = []

    items = root.findall(".//item")
    if items:
        for node in items[:max_items]:
            title = strip_html(node.findtext("title") or "")
            link = (node.findtext("link") or "").strip()
            desc = strip_html(node.findtext("description") or "")
            pub = (node.findtext("pubDate") or now_iso).strip()
            source_name = strip_html(node.findtext("source") or src.get("name") or "RSS")
            if not title:
                continue
            item = {
                "title": title,
                "summary": desc[:400],
                "url": link,
                "source": source_name,
                "published_at": pub,
                "region": src.get("region") or "Global",
                "country": src.get("country") or "INTL",
                "admin1": src.get("admin1"),
                "city": src.get("city"),
                "topic": src.get("topic") or "general",
                "lang": src.get("lang") or "en",
                "tier": src.get("tier") or "L1",
            }
            item["id"] = article_fingerprint(item)
            results.append(item)
        return results

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    entries = root.findall(".//atom:entry", ns) or root.findall(".//{http://www.w3.org/2005/Atom}entry")
    for entry in entries[:max_items]:
        title = strip_html(entry.findtext("{http://www.w3.org/2005/Atom}title") or "")
        link_el = entry.find("{http://www.w3.org/2005/Atom}link")
        link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
        summary = strip_html(
            entry.findtext("{http://www.w3.org/2005/Atom}summary")
            or entry.findtext("{http://www.w3.org/2005/Atom}content")
            or ""
        )
        pub = (
            entry.findtext("{http://www.w3.org/2005/Atom}updated")
            or entry.findtext("{http://www.w3.org/2005/Atom}published")
            or now_iso
        ).strip()
        if not title:
            continue
        item = {
            "title": title,
            "summary": summary[:400],
            "url": link,
            "source": src.get("name") or "Atom",
            "published_at": pub,
            "region": src.get("region") or "Global",
            "country": src.get("country") or "INTL",
            "admin1": src.get("admin1"),
            "city": src.get("city"),
            "topic": src.get("topic") or "general",
            "lang": src.get("lang") or "en",
            "tier": src.get("tier") or "L1",
        }
        item["id"] = article_fingerprint(item)
        results.append(item)
    return results


def fetch_channel(sources: list[dict], state: dict, workers: int = 8) -> list[dict]:
    collected: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_rss_items, src): src for src in sources}
        for fut in concurrent.futures.as_completed(futures):
            src = futures[fut]
            try:
                rows = fut.result()
                mark_source_result(state, src["id"], ok=True)
                collected.extend(rows)
                print(f"[OK] {src.get('tier')} {src.get('name')}: {len(rows)}")
            except Exception as exc:
                mark_source_result(state, src["id"], ok=False)
                print(f"[WARN] {src.get('id')} ({src.get('name')}): {exc}")
    return collected


def maybe_summarize_batch(articles: list[dict], limit: int = 20) -> None:
    if not (LLM_API_KEY and LLM_BASE_URL and LLM_MODEL):
        return
    endpoint = f"{LLM_BASE_URL}/chat/completions"
    for item in articles[:limit]:
        if item.get("summary") and len(item["summary"]) >= 60:
            continue
        prompt = (
            "Summarize this news item concisely in 1-2 sentences in its original language:\n"
            f"Title: {item['title']}\nSnippet: {item.get('summary', '')}"
        )
        body = json.dumps(
            {
                "model": LLM_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            endpoint,
            data=body,
            headers={
                "Authorization": f"Bearer {LLM_API_KEY}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                content = data["choices"][0]["message"]["content"].strip()
                if content:
                    item["summary"] = content[:400]
        except Exception as exc:
            print(f"[LLM-SKIP] {item.get('id')}: {exc}")


def load_previous_articles() -> list[dict]:
    if not os.path.exists(LATEST_PATH):
        return []
    try:
        with open(LATEST_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("articles", [])
    except Exception:
        return []


def build_facets(articles: list[dict]) -> dict:
    regions, cities, topics, languages = set(), set(), set(), set()
    for a in articles:
        if a.get("region"):
            regions.add(a["region"])
        if a.get("city"):
            cities.add(a["city"])
        if a.get("topic"):
            topics.add(a["topic"])
        if a.get("lang"):
            languages.add(a["lang"])
    return {
        "regions": sorted(regions),
        "cities": sorted(cities),
        "topics": sorted(topics),
        "languages": sorted(languages),
    }


def prune_history_files(now_utc: dt.datetime) -> None:
    if not os.path.isdir(HISTORY_DIR):
        return
    cutoff = (now_utc - dt.timedelta(days=HISTORY_MAX_DAYS)).strftime("%Y-%m-%d")
    for fname in os.listdir(HISTORY_DIR):
        if not fname.endswith(".json"):
            continue
        day = fname[:-5]
        if day < cutoff:
            try:
                os.remove(os.path.join(HISTORY_DIR, fname))
            except OSError:
                pass


def write_outputs(articles: list[dict], local_city: str | None) -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(HISTORY_DIR, exist_ok=True)
    os.makedirs(CITIES_DIR, exist_ok=True)

    now_utc = dt.datetime.now(dt.timezone.utc)
    updated_at = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    payload = {
        "updated_at": updated_at,
        "count": len(articles),
        "facets": build_facets(articles),
        "articles": articles,
    }
    with open(LATEST_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    day_file = os.path.join(HISTORY_DIR, f"{now_utc.strftime('%Y-%m-%d')}.json")
    with open(day_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    prune_history_files(now_utc)

    if local_city:
        slug = re.sub(r"[^a-z0-9]+", "-", local_city.lower()).strip("-") or "local"
        city_rows = [a for a in articles if (a.get("city") or "").lower() == local_city.lower()]
        with open(os.path.join(CITIES_DIR, f"{slug}.json"), "w", encoding="utf-8") as f:
            json.dump(
                {"city": local_city, "updated_at": updated_at, "articles": city_rows},
                f,
                ensure_ascii=False,
                indent=2,
            )
    return updated_at


def main() -> None:
    local_city = (os.getenv("LOCAL_CITY_QUERY") or "").strip() or None
    local_region = (os.getenv("LOCAL_REGION_QUERY") or "").strip() or None
    local_country = (os.getenv("LOCAL_COUNTRY_QUERY") or "").strip() or None

    static_sources = load_static_sources()
    state, national_sources, local_sources = build_dual_channel_plan(
        static_sources=static_sources,
        local_city=local_city,
        local_region=local_region,
        local_country=local_country,
    )

    national_items = fetch_channel(national_sources, state, workers=8)
    local_items = fetch_channel(local_sources, state, workers=6)
    save_dynamic_state(state)

    merged_map: dict[str, dict] = {}
    for item in (local_items + national_items + load_previous_articles()):
        aid = item.get("id") or article_fingerprint(item)
        item["id"] = aid
        if aid not in merged_map:
            merged_map[aid] = item

    merged_articles = list(merged_map.values())[:MAX_TOTAL_ARTICLES]
    maybe_summarize_batch(merged_articles, limit=15)

    updated_at = write_outputs(merged_articles, local_city)
    print(
        f"[DONE] total={len(merged_articles)} local={len(local_items)} "
        f"national={len(national_items)} updated_at={updated_at}"
    )


if __name__ == "__main__":
    main()