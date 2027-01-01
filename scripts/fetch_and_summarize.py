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

LEDGER_PATH = os.path.join(ROOT_DIR, "config", "fetch_ledger.json")
DATA_DIR = os.path.join(ROOT_DIR, "docs", "data")
HISTORY_DIR = os.path.join(DATA_DIR, "history")
LATEST_PATH = os.path.join(DATA_DIR, "latest.json")

MAX_TOTAL_ARTICLES = 900
TOPIC_FLOOR_QUOTA = 35
REQUEST_TIMEOUT = 14
DEFAULT_BATCH_SIZE = 48
DEFAULT_TTL_SECONDS = 21600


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


def select_batch(sources: list[dict], ledger: dict, focused: bool, limit: int | None = None) -> list[dict]:
    if focused:
        return sources
    now_ts = int(time.time())
    entries = ledger.setdefault("entries", {})
    batch_size = limit or int(ledger.get("batch_size", DEFAULT_BATCH_SIZE))

    def sort_key(src: dict):
        e = entries.get(src["id"], {})
        expires_at = int(e.get("expires_at", 0))
        is_fresh = 1 if expires_at > now_ts else 0
        last_ts = int(e.get("last_fetched_at", 0))
        return (is_fresh, last_ts)

    return sorted(sources, key=sort_key)[:batch_size]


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
            "User-Agent": "Mozilla/5.0 (compatible; DailyNewsBot/3.2)",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        raw = resp.read()

    root = ET.fromstring(raw)
    max_items = int(src.get("max_items", 20))
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    results = []

    # 兼容 RSS <item> 与 YouTube/Atom <entry>
    nodes = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
    for node in nodes[:max_items]:
        title = strip_html(
            node.findtext("title")
            or node.findtext("{http://www.w3.org/2005/Atom}title")
            or ""
        )
        link = (node.findtext("link") or "").strip()
        if not link:
            link_el = node.find("{http://www.w3.org/2005/Atom}link")
            if link_el is not None:
                link = (link_el.attrib.get("href") or "").strip()
        desc = strip_html(
            node.findtext("description")
            or node.findtext("{http://www.w3.org/2005/Atom}summary")
            or ""
        )
        pub = (
            node.findtext("pubDate")
            or node.findtext("{http://www.w3.org/2005/Atom}published")
            or now_iso
        ).strip()
        source_name = strip_html(node.findtext("source") or src.get("name") or "Feed")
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


def fetch_bridge_json_items(src: dict) -> list[dict]:
    """预留：对接自建 RSSHub / JSON 桥接端点"""
    req = urllib.request.Request(src["url"], headers={"User-Agent": "DailyNewsBridge/1.0"})
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    rows = payload.get("items") if isinstance(payload, dict) else payload
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    out = []
    for r in (rows or [])[: int(src.get("max_items", 20))]:
        title = strip_html(r.get("title") or "")
        if not title:
            continue
        item = {
            "title": title,
            "summary": strip_html(r.get("summary") or "")[:360],
            "url": (r.get("url") or "").strip(),
            "source": r.get("source") or src.get("name") or "Bridge",
            "published_at": r.get("published_at") or now_iso,
            "region": src.get("region") or "Europe",
            "country": src.get("country") or "FR",
            "admin1": src.get("admin1") or "",
            "city": src.get("city") or "",
            "topic": src.get("topic") or "breaking",
            "lang": src.get("lang") or "fr",
            "tier": src.get("tier") or "L3",
        }
        item["id"] = article_fingerprint(item)
        out.append(item)
    return out


FETCHERS = {
    "rss": fetch_rss_items,
    "bridge_json": fetch_bridge_json_items,
}


def fetch_batch(sources: list[dict], state: dict, ledger: dict, workers: int = 4) -> list[dict]:
    collected = []
    now_ts = int(time.time())
    ttl = int(ledger.get("ttl_seconds", DEFAULT_TTL_SECONDS))
    entries = ledger.setdefault("entries", {})

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(FETCHERS.get(src.get("type", "rss"), fetch_rss_items), src): src
            for src in sources
        }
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


def fetch_lanes_parallel(
    lanes: dict[str, list[dict]],
    state: dict,
    ledger: dict,
    lane_workers: int = 4,
    per_lane_workers: int = 4,
) -> list[dict]:
    results: list[dict] = []

    def run_lane(lane_name: str, srcs: list[dict]) -> list[dict]:
        if not srcs:
            return []
        print(f"[LANE:{lane_name}] start sources={len(srcs)}")
        return fetch_batch(srcs, state, ledger, workers=per_lane_workers)

    with concurrent.futures.ThreadPoolExecutor(max_workers=lane_workers) as lane_pool:
        fut_map = {lane_pool.submit(run_lane, k, v): k for k, v in lanes.items()}
        for fut in concurrent.futures.as_completed(fut_map):
            name = fut_map[fut]
            try:
                rows = fut.result()
                results.extend(rows)
                print(f"[LANE:{name}] done items={len(rows)}")
            except Exception as exc:
                print(f"[LANE:{name}] error={exc}")
    return results


def merge_with_topic_floor(
    fresh_items: list[dict],
    prev_items: list[dict],
    max_total: int = MAX_TOTAL_ARTICLES,
    floor_per_topic: int = TOPIC_FLOOR_QUOTA,
) -> list[dict]:
    merged: dict[str, dict] = {}
    for item in fresh_items + prev_items:
        aid = item.get("id") or article_fingerprint(item)
        item["id"] = aid
        if aid not in merged:
            merged[aid] = item

    by_topic: dict[str, list[dict]] = {}
    for item in merged.values():
        by_topic.setdefault(item.get("topic") or "breaking", []).append(item)

    selected: list[dict] = []
    used_ids: set[str] = set()

    for items in by_topic.values():
        for it in items[:floor_per_topic]:
            if it["id"] not in used_ids:
                selected.append(it)
                used_ids.add(it["id"])

    for it in merged.values():
        if len(selected) >= max_total:
            break
        if it["id"] not in used_ids:
            selected.append(it)
            used_ids.add(it["id"])

    return selected[:max_total]


def load_previous_articles() -> list[dict]:
    if not os.path.exists(LATEST_PATH):
        return []
    try:
        with open(LATEST_PATH, "r", encoding="utf-8") as f:
            return json.load(f).get("articles", [])
    except Exception:
        return []


def build_clean_facets() -> dict:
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
    focused = mode == "focused"
    lanes = {
        "local_cities": select_batch(local_sources, ledger := load_ledger(), focused=focused, limit=20),
        "core_breaking": [s for s in national_sources if s.get("topic") == "breaking"][:12],
        "topics_media_tech": [
            s for s in national_sources if s.get("topic") in {"movies_tv", "music", "tech", "ai"}
        ][:16],
        "topics_market_life": [
            s
            for s in national_sources
            if s.get("topic") not in {"breaking", "movies_tv", "music", "tech", "ai"}
        ][:20],
    }

    fresh_items = fetch_lanes_parallel(lanes, state, ledger, lane_workers=4, per_lane_workers=4)
    save_dynamic_state(state)
    save_ledger(ledger)

    articles = merge_with_topic_floor(fresh_items, load_previous_articles())
    updated_at = write_outputs(articles, mode)
    print(f"[DONE] mode={mode} fresh={len(fresh_items)} total={len(articles)} updated_at={updated_at}")


if __name__ == "__main__":
    main()