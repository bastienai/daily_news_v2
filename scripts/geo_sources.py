import hashlib
import json
import os
import time
from urllib.parse import quote_plus

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR) if os.path.basename(SCRIPT_DIR) == "scripts" else SCRIPT_DIR
CONFIG_DIR = os.path.join(ROOT_DIR, "config")
DYNAMIC_SOURCES_PATH = os.path.join(CONFIG_DIR, "dynamic_sources.json")

# 全球国家种子目录（可按需继续扩充）
WORLD_COUNTRIES = [
    {"code": "FR", "name": "France", "region": "Europe", "hl": "fr", "gl": "FR", "ceid": "FR:fr"},
    {"code": "DE", "name": "Germany", "region": "Europe", "hl": "de", "gl": "DE", "ceid": "DE:de"},
    {"code": "GB", "name": "United Kingdom", "region": "Europe", "hl": "en", "gl": "GB", "ceid": "GB:en"},
    {"code": "IT", "name": "Italy", "region": "Europe", "hl": "it", "gl": "IT", "ceid": "IT:it"},
    {"code": "ES", "name": "Spain", "region": "Europe", "hl": "es", "gl": "ES", "ceid": "ES:es"},
    {"code": "US", "name": "United States", "region": "North America", "hl": "en", "gl": "US", "ceid": "US:en"},
    {"code": "CA", "name": "Canada", "region": "North America", "hl": "en", "gl": "CA", "ceid": "CA:en"},
    {"code": "JP", "name": "Japan", "region": "Asia", "hl": "ja", "gl": "JP", "ceid": "JP:ja"},
    {"code": "CN", "name": "China", "region": "Asia", "hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"},
    {"code": "IN", "name": "India", "region": "Asia", "hl": "en", "gl": "IN", "ceid": "IN:en"},
    {"code": "AU", "name": "Australia", "region": "Oceania", "hl": "en", "gl": "AU", "ceid": "AU:en"},
    {"code": "BR", "name": "Brazil", "region": "South America", "hl": "pt-419", "gl": "BR", "ceid": "BR:pt-419"},
]

# 常见国家级主流媒体 RSS 补充（可与 config/sources.json 合并）
NATIONAL_MAINSTREAM_RSS = {
    "FR": [
        ("france24-en", "France 24 EN", "https://www.france24.com/en/rss", "en", "world"),
        ("franceinfo-fr", "franceinfo", "https://www.francetvinfo.fr/titres.rss", "fr", "general"),
    ],
    "GB": [
        ("bbc-world", "BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml", "en", "world"),
    ],
    "US": [
        ("npr-news", "NPR News", "https://feeds.npr.org/1001/rss.xml", "en", "general"),
    ],
}


def build_gnews_url(query: str, hl: str = "en", gl: str = "US", ceid: str = "US:en") -> str:
    return (
        f"https://news.google.com/rss/search"
        f"?q={quote_plus(query)}&hl={quote_plus(hl)}&gl={quote_plus(gl)}&ceid={quote_plus(ceid)}"
    )


def _source_id(key: str) -> str:
    return "dyn-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def load_dynamic_state() -> dict:
    if os.path.exists(DYNAMIC_SOURCES_PATH):
        with open(DYNAMIC_SOURCES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("sources", {})
            data.setdefault("cursor", 0)
            return data
    return {"sources": {}, "cursor": 0}


def save_dynamic_state(state: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(DYNAMIC_SOURCES_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)


def find_country(country_code: str | None = None, region_hint: str | None = None) -> dict:
    if country_code:
        code = country_code.strip().upper()
        for c in WORLD_COUNTRIES:
            if c["code"] == code:
                return c
    if region_hint:
        low = region_hint.lower()
        for c in WORLD_COUNTRIES:
            if c["name"].lower() in low or c["region"].lower() in low:
                return c
    return {"code": "FR", "name": "France", "region": "Europe", "hl": "fr", "gl": "FR", "ceid": "FR:fr"}


def register_source(state: dict, src: dict) -> dict:
    sid = src["id"]
    existing = state["sources"].get(sid)
    if existing:
        existing.update({k: v for k, v in src.items() if k not in {"fail_count", "last_fetched", "enabled"}})
        existing.setdefault("fail_count", 0)
        existing.setdefault("last_fetched", 0)
        existing.setdefault("enabled", True)
        return existing
    src.setdefault("fail_count", 0)
    src.setdefault("last_fetched", 0)
    src.setdefault("enabled", True)
    state["sources"][sid] = src
    return src


def build_dual_channel_plan(
    static_sources: list[dict],
    local_city: str | None = None,
    local_region: str | None = None,
    local_country: str | None = None,
    rotation_batch: int = 4,
    max_national: int = 30,
    max_local: int = 25,
) -> tuple[dict, list[dict], list[dict]]:
    """
    返回 (state, national_sources, local_sources)，双通道分开配额，避免全国源挤爆本地源。
    """
    state = load_dynamic_state()
    country_meta = find_country(local_country, local_region)

    national_pool: list[dict] = []
    local_pool: list[dict] = []

    # 1. 静态源按 tier 分流
    for s in static_sources:
        if not s.get("enabled", True):
            continue
        tier = s.get("tier", "L1")
        if tier == "L3":
            local_pool.append(s)
        else:
            national_pool.append(s)

    # 2. 国家主流通道：固定主流 RSS + Google News 国家级查询
    for sid, name, url, lang, topic in NATIONAL_MAINSTREAM_RSS.get(country_meta["code"], []):
        src = register_source(state, {
            "id": sid,
            "name": name,
            "tier": "L2",
            "type": "rss",
            "url": url,
            "region": country_meta["region"],
            "country": country_meta["code"],
            "admin1": None,
            "city": None,
            "topic": topic,
            "lang": lang,
            "max_items": 25,
        })
        national_pool.append(src)

    nat_query = f'"{country_meta["name"]}" (news OR politics OR economy OR society)'
    nat_src = register_source(state, {
        "id": _source_id(f"L2:{country_meta['code']}"),
        "name": f"Auto GNews {country_meta['name']} Mainstream",
        "tier": "L2",
        "type": "rss",
        "url": build_gnews_url(nat_query, country_meta["hl"], country_meta["gl"], country_meta["ceid"]),
        "region": country_meta["region"],
        "country": country_meta["code"],
        "admin1": None,
        "city": None,
        "topic": "general",
        "lang": country_meta["hl"],
        "max_items": 25,
    })
    national_pool.append(nat_src)

    # 3. 全球轮转自动扩源（每次补几个国家的主流查询）
    total_c = len(WORLD_COUNTRIES)
    cursor = state.get("cursor", 0) % max(total_c, 1)
    for i in range(min(rotation_batch, total_c)):
        c = WORLD_COUNTRIES[(cursor + i) % total_c]
        q = f'"{c["name"]}"'
        src = register_source(state, {
            "id": _source_id(f"L2-ROT:{c['code']}"),
            "name": f"Auto GNews {c['name']}",
            "tier": "L2",
            "type": "rss",
            "url": build_gnews_url(q, c["hl"], c["gl"], c["ceid"]),
            "region": c["region"],
            "country": c["code"],
            "admin1": None,
            "city": None,
            "topic": "world",
            "lang": c["hl"],
            "max_items": 15,
        })
        national_pool.append(src)
    state["cursor"] = (cursor + rotation_batch) % max(total_c, 1)

    # 4. 城市本地通道：城市 -> 大区/省份 -> 国家 多级动态建源
    levels = []
    if local_city:
        q_city = f'"{local_city}"' + (f' OR "{local_region}"' if local_region else "")
        levels.append(("city", local_city, q_city))
    if local_region:
        q_adm = f'"{local_region}" OR "{country_meta["name"]}"'
        levels.append(("admin1", local_region, q_adm))
    levels.append(("country", country_meta["name"], f'"{country_meta["name"]}" local news'))

    for level_name, label, query in levels:
        src = register_source(state, {
            "id": _source_id(f"L3:{country_meta['code']}:{local_region}:{local_city}:{level_name}"),
            "name": f"Auto Local ({level_name}): {label}",
            "tier": "L3",
            "type": "rss",
            "url": build_gnews_url(query, country_meta["hl"], country_meta["gl"], country_meta["ceid"]),
            "region": country_meta["region"],
            "country": country_meta["code"],
            "admin1": local_region,
            "city": local_city if level_name == "city" else None,
            "topic": "local",
            "lang": country_meta["hl"],
            "max_items": 20,
        })
        local_pool.append(src)

    # 5. 冷却过滤与双通道截断
    def filter_active(pool: list[dict], limit: int) -> list[dict]:
        seen = set()
        out = []
        for s in pool:
            if s["id"] in seen:
                continue
            seen.add(s["id"])
            if not s.get("enabled", True) or s.get("fail_count", 0) >= 5:
                continue
            out.append(s)
            if len(out) >= limit:
                break
        return out

    return state, filter_active(national_pool, max_national), filter_active(local_pool, max_local)


def mark_source_result(state: dict, source_id: str, ok: bool) -> None:
    src = state["sources"].get(source_id)
    if not src:
        return
    src["last_fetched"] = int(time.time())
    if ok:
        src["fail_count"] = 0
    else:
        src["fail_count"] = src.get("fail_count", 0) + 1
        if src["fail_count"] >= 8:
            src["enabled"] = False