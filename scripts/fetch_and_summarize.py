import concurrent.futures
import datetime as dt
import json
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
for _p in (ROOT_DIR, SCRIPT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from connectors import fetch_with_fallback, fingerprint
from d1_client import fetch_active_sources_from_d1, sync_ledger_to_d1
from geo_sources import (
    ROOT_DIR as GEO_ROOT_DIR,
    TOPICS,
    build_mode_plan,
    get_admin_catalog,
    mark_source_result,
    save_dynamic_state,
)

LEDGER_PATH = os.path.join(GEO_ROOT_DIR, "config", "fetch_ledger.json")
EXT_PATH = os.path.join(GEO_ROOT_DIR, "config", "external_sources.json")
DATA_DIR = os.path.join(GEO_ROOT_DIR, "docs", "data")
HISTORY_DIR = os.path.join(DATA_DIR, "history")
LATEST_PATH = os.path.join(DATA_DIR, "latest.json")

MAX_TOTAL_ARTICLES = 900
TOPIC_FLOOR_QUOTA = 35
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
    return {"version": 1, "batch_size": DEFAULT_BATCH_SIZE, "ttl_seconds": DEFAULT_TTL_SECONDS, "entries": {}}


def save_ledger(ledger: dict) -> None:
    os.makedirs(os.path.dirname(LEDGER_PATH), exist_ok=True)
    ledger["last_run_at"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(LEDGER_PATH, "w", encoding="utf-8") as f:
        json.dump(ledger, f, ensure_ascii=False, indent=2, sort_keys=True)


def load_external_sources_fallback() -> list[dict]:
    d1_rows = fetch_active_sources_from_d1()
    if d1_rows:
        return d1_rows
    if not os.path.exists(EXT_PATH):
        return []
    try:
        with open(EXT_PATH, "r", encoding="utf-8") as f:
            rows = json.load(f).get("sources") or []
        return [s for s in rows if s.get("enabled", True) and s.get("status", "active") == "active"]
    except Exception:
        return []


def select_batch(sources: list[dict], ledger: dict, focused: bool, limit: int | None = None) -> list[dict]:
    if focused:
        return sources
    now_ts = int(time.time())
    entries = ledger.setdefault("entries", {})
    batch_size = limit or int(ledger.get("batch_size", DEFAULT_BATCH_SIZE))
    return sorted(
        sources,
        key=lambda s: (
            1 if int(entries.get(s["id"], {}).get("expires_at", 0)) > now_ts else 0,
            int(entries.get(s["id"], {}).get("last_fetched_at", 0)),
        ),
    )[:batch_size]


def fetch_batch(sources: list[dict], state: dict, ledger: dict, workers: int = 4) -> list[dict]:
    collected: list[dict] = []
    now_ts = int(time.time())
    default_ttl = int(ledger.get("ttl_seconds", DEFAULT_TTL_SECONDS))
    entries = ledger.setdefault("entries", {})

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_with_fallback, src): src for src in sources}
        for fut in concurrent.futures.as_completed(futures):
            src = futures[fut]
            sid = src["id"]
            ttl = int(src.get("ttl_seconds") or default_ttl)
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
                    "last_error": "",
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
                    "last_error": str(exc)[:300],
                }
                print(f"[WARN] {sid} ({src.get('name')}): {exc}")
    return collected


def fetch_lanes_parallel(lanes: dict[str, list[dict]], state: dict, ledger: dict) -> list[dict]:
    results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as lane_pool:
        fut_map = {
            lane_pool.submit(fetch_batch, srcs, state, ledger, 4): name
            for name, srcs in lanes.items()
            if srcs
        }
        for fut in concurrent.futures.as_completed(fut_map):
            name = fut_map[fut]
            try:
                rows = fut.result()
                results.extend(rows)
                print(f"[LANE:{name}] done items={len(rows)}")
            except Exception as exc:
                print(f"[LANE:{name}] error={exc}")
    return results


def merge_with_topic_floor(fresh_items: list[dict], prev_items: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for item in fresh_items + prev_items:
        aid = item.get("id") or fingerprint(item.get("url", ""), item.get("title", ""))
        item["id"] = aid
        if aid not in merged:
            merged[aid] = item

    by_topic: dict[str, list[dict]] = {}
    for item in merged.values():
        by_topic.setdefault(item.get("topic") or "breaking", []).append(item)

    selected: list[dict] = []
    used: set[str] = set()
    for items in by_topic.values():
        for it in items[:TOPIC_FLOOR_QUOTA]:
            if it["id"] not in used:
                selected.append(it)
                used.add(it["id"])
    for it in merged.values():
        if len(selected) >= MAX_TOTAL_ARTICLES:
            break
        if it["id"] not in used:
            selected.append(it)
            used.add(it["id"])
    return selected[:MAX_TOTAL_ARTICLES]


def load_previous_articles() -> list[dict]:
    if not os.path.exists(LATEST_PATH):
        return []
    try:
        with open(LATEST_PATH, "r", encoding="utf-8") as f:
            return json.load(f).get("articles", [])
    except Exception:
        return []


def write_outputs(articles: list[dict], mode: str) -> str:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(HISTORY_DIR, exist_ok=True)
    now_utc = dt.datetime.now(dt.timezone.utc)
    updated_at = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    catalog = get_admin_catalog()
    countries = sorted({(c["country"], c["country_name"], c["macro"]) for c in catalog})
    payload = {
        "updated_at": updated_at,
        "mode": mode,
        "count": len(articles),
        "facets": {
            "topics": list(TOPICS.keys()),
            "countries": [{"code": k, "name": n, "macro": m} for k, n, m in countries],
            "admin_catalog": catalog,
        },
        "articles": articles,
    }
    with open(LATEST_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with open(os.path.join(HISTORY_DIR, f"{now_utc.strftime('%Y-%m-%d')}.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return updated_at


def main() -> None:
    local_city = (os.getenv("LOCAL_CITY_QUERY") or "").strip() or None
    local_admin1 = (os.getenv("LOCAL_REGION_QUERY") or "").strip() or None
    local_country = (os.getenv("LOCAL_COUNTRY_QUERY") or "").strip() or None

    state, mode, national_sources, local_sources = build_mode_plan(
        local_city=local_city, local_admin1=local_admin1, local_country=local_country
    )
    ext_sources = load_external_sources_fallback()
    ledger = load_ledger()
    focused = mode == "focused"

    lanes = {
        "local_cities": select_batch(local_sources, ledger, focused=focused, limit=20),
        "core_breaking": [s for s in national_sources if s.get("topic") == "breaking"][:12],
        "topics_media_tech": [s for s in national_sources if s.get("topic") in {"movies_tv", "music", "tech", "ai"}][:16],
        "external_d1": ext_sources[:20],
    }

    fresh_items = fetch_lanes_parallel(lanes, state, ledger)
    save_dynamic_state(state)
    save_ledger(ledger)
    sync_ledger_to_d1(ledger["entries"])

    articles = merge_with_topic_floor(fresh_items, load_previous_articles())
    updated_at = write_outputs(articles, mode)
    print(f"[DONE] mode={mode} fresh={len(fresh_items)} total={len(articles)} updated_at={updated_at}")


if __name__ == "__main__":
    main()