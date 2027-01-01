import concurrent.futures
import datetime as dt
import hashlib
import html
import json
import os
import re
import time
import urllib.request
import xml.etree.ElementTree as ET

from geo_sources import (
    ROOT_DIR,
    TOPICS,
    build_mode_plan,
    get_admin_catalog,
    mark_source_result,
    save_dynamic_state,
)

SOURCES_PATH = os.path.join(ROOT_DIR, "config", "sources.json")
LEDGER_PATH = os.path.join(ROOT_DIR, "config", "fetch_ledger.json")
DATA_DIR = os.path.join(ROOT_DIR, "docs", "data")
HISTORY_DIR = os.path.join(DATA_DIR, "history")
LATEST_PATH = os.path.join(DATA_DIR, "latest.json")

MAX_TOTAL_ARTICLES = 600
HISTORY_MAX_DAYS = 7
REQUEST_TIMEOUT = 14
DEFAULT_BATCH_SIZE = 30
DEFAULT_TTL_SECONDS = 21600  # 6 小时


def load_ledger() -> dict:
    if os.path.exists(LEDGER_PATH):
        try:
            with open(LEDGER_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                data.setdefault("entries", {})
                data.setdefault("batch_size", DEFAULT_BATCH_SIZE)
                data.setdefault("ttl_seconds", DEFAULT_TTL_SECONDS)
                return data
        except Exception:
            pass
    return {
        "version": 1,
        "batch_size": DEFAULT_BATCH_SIZE,
        "ttl_seconds": DEFAULT_TTL_SECONDS,
        "cursor": 0,
        "last_run_at": None,
        "entries": {},
    }


def save_ledger(ledger: dict) -> None:
    os.makedirs(os.path.dirname(LEDGER_PATH), exist_ok=True)
    ledger["last_run_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(LEDGER_PATH, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=2, sort_keys=True)


def select_batch(sources: list[dict], ledger: dict, focused: bool) -> list[dict]:
    """模式二直接全跑当前地区；模式一按到期时间优先 + 批大小截断"""
    if focused:
        return sources
    now_ts = int(time.time())
    entries = ledger.setdefault("entries", {})
    batch_size = int(ledger.get("batch_size", DEFAULT_BATCH_SIZE))

    # 过期或从未抓过的优先，按 last_fetched_at 升序排列
    def sort_key(src: dict):
        e = entries.get(src["id"], {})
        expires_at = int(e.get("expires_at", 0))
        is_fresh = 1 if expires_at > now_ts else 0
        last_ts = int(e.get("last_fetched_at", 0))
        return (is_fresh, last_ts)

    ordered = sorted(sources, key=sort_key)
    return ordered[:batch_size]


def strip_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", " ", text or "")
    clean = html.unescape(clean)
    return re.sub(r"\s+", " ", clean).strip()


def article_fingerprint(item: dict) -> str:
    title = re.sub(r"\W+", "", (item.get("title") or "").lower())
    url = str(item.get("url") or "").split("?")[0].lower()
    return hashlib.sha1(f"{url}|{title[:80]}".encode("utf-8")).hexdigest()[:16]


def fetch_rss_items(src: dict) -> list[dict]:
    req = urllib.request.Request(
        src["url"],
        headers={
            "User-Agent": "Mozilla/5.0 (compatible; DailyNewsBot/3.0)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        raw = resp.read()

    root = ET.fromstring(raw)
    max_items = int(src.get("max_items", 15))
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    results = []

    for node in root.findall(".//item")[:max_items]:
        title = strip_html(node.findtext("title") or "")
        link = (node.findtext("link") or "").strip()
        desc = strip_html(node.findtext("description") or "")
        pub = (node.findtext("pubDate") or now_iso).strip()
        source_name = strip_html(node.findtext("source") or src.get("name") or "RSS")
        if not title:
            continue
        item = {
            "title": title,
            "summary": desc[:360],
            "url": link,
            "source": source_name,
            "published_at": pub,
            "region": src.get("region") or "Europe",
            "country": src.get("country") or "FR",
            "admin1": src.get("admin1") or "",
            "city": src.get("city") or "",
            "topic": src.get("topic") or "breaking",
            "lang": src.get("lang") or "fr",
            "tier": src.get("tier") or "L2",
        }
        item["id"] = article_fingerprint(item)
        results.append(item)
    return results


def fetch_batch(sources: list[dict], state: dict, ledger: dict, workers: int = 8) -> list[dict]:
    collected = []
    now_ts = int(time.time())
    ttl = int(ledger.get("ttl_seconds", DEFAULT_TTL_SECONDS))
    entries = ledger.setdefault("entries", {})

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_rss_items, src): src for src in sources}
        for fut in concurrent.futures.as_completed(futures):
            src = futures[fut]
            sid = src["id"]
            try:
                rows = fut.result()
                mark_source_result(state, sid, ok=True)
                entries[sid] = {
                    "country": src.get("country"),
                    "admin1": src.get("admin1"),
                    "city": src.get("city"),
                    "topic": src.get("topic"),
                    "last_fetched_at": now_ts,
                    "expires_at": now_ts + ttl,
                    "fail_count": 0,
                    "last_count": len(rows),
                }
                collected.extend(rows)
                print(f"[OK] {src.get('name')}: {len(rows)}")
            except Exception as exc:
                mark_source_result(state, sid, ok=False)
                prev = entries.get(sid, {})
                fails = int(prev.get("fail_count", 0)) + 1
                entries[sid] = {
                    "country": src.get("country"),
                    "admin1": src.get("admin1"),
                    "city": src.get("city"),
                    "topic": src.get("topic"),
                    "last_fetched_at": now_ts,
                    "expires_at": now_ts + min(ttl, 1800 * fails),
                    "fail_count": fails,
                    "last_count": 0,
                }
                print(f"[WARN] {sid} ({src.get('name')}): {exc}")
    return collected


def load_previous_articles() -> list[dict]:
    if not os.path.exists(LATEST_PATH):
        return []
    try:
        with open(LATEST_PATH, "r", encoding="utf-8") as f:
            return json.load(f).get("articles", [])
    except Exception:
        return []


def build_clean_facets() -> dict:
    """严格只从 admin_catalog 与 TOPICS 生成，杜绝跨层级串味"""
    catalog = get_admin_catalog()
    countries = sorted({(c["country"], c["country_name"], c["macro"]) for c in catalog})
    return {
        "topics": list(TOPICS.keys()),
        "countries": [{"code": k, "name": n, "macro": m} for k, n, m in countries],
        "admin_catalog": catalog,
    }


def write_outputs(articles: list[dict], mode: str) -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(HISTORY_DIR, exist_ok=True)

    now_utc = dt.datetime.now(dt.timezone.utc)
    updated_at = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")

    payload = {
        "updated_at": updated_at,
        "mode": mode,
        "count": len(articles),
        "facets": build_clean_facets(),
        "articles": articles,
    }
    with open(LATEST_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    day_file = os.path.join(HISTORY_DIR, f"{now_utc.strftime('%Y-%m-%d')}.json")
    with open(day_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return updated_at


def main() -> None:
    local_city = (os.getenv("LOCAL_CITY_QUERY") or "").strip() or None
    local_admin1 = (os.getenv("LOCAL_REGION_QUERY") or "").strip() or None
    local_country = (os.getenv("LOCAL_COUNTRY_QUERY") or "").strip() or None

    state, mode, national_sources, local_sources = build_mode_plan(
        local_city=local_city,
        local_admin1=local_admin1,
        local_country=local_country,
    )
    all_sources = local_sources + national_sources
    ledger = load_ledger()
    batch_sources = select_batch(all_sources, ledger, focused=(mode == "focused"))

    print(f"[PLAN] mode={mode} total_candidates={len(all_sources)} batch={len(batch_sources)}")
    fresh_items = fetch_batch(batch_sources, state, ledger, workers=8)
    save_dynamic_state(state)
    save_ledger(ledger)

    merged = {}
    for item in fresh_items + load_previous_articles():
        aid = item.get("id") or article_fingerprint(item)
        item["id"] = aid
        if aid not in merged:
            merged[aid] = item

    articles = list(merged.values())[:MAX_TOTAL_ARTICLES]
    updated_at = write_outputs(articles, mode)
    print(f"[DONE] mode={mode} fresh={len(fresh_items)} total={len(articles)} updated_at={updated_at}")


if __name__ == "__main__":
    main()