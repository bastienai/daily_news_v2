import hashlib
import json
import os
import time
from urllib.parse import quote_plus

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR) if os.path.basename(SCRIPT_DIR) == "scripts" else SCRIPT_DIR
CONFIG_DIR = os.path.join(ROOT_DIR, "config")
DYNAMIC_SOURCES_PATH = os.path.join(CONFIG_DIR, "dynamic_sources.json")

TOPICS = {
    "breaking": {
        "label": "Breaking / Live",
        "query_en": "(breaking news OR live updates OR latest news)",
        "query_fr": "(alerte info OR en direct OR actualités)",
    },
    "tech": {
        "label": "Tech",
        "query_en": "(technology OR gadgets OR software OR cybersecurity)",
        "query_fr": "(technologie OR numérique OR cybersécurité)",
    },
    "ai": {
        "label": "AI",
        "query_en": "(artificial intelligence OR LLM OR OpenAI OR Gemini OR robotics)",
        "query_fr": "(intelligence artificielle OR IA OR robotique)",
    },
    "finance": {
        "label": "Finance",
        "query_en": "(finance OR central bank OR interest rates OR macroeconomy)",
        "query_fr": "(finance OR banque centrale OR économie OR taux)",
    },
    "stocks": {
        "label": "Stocks",
        "query_en": "(stock market OR Wall Street OR earnings OR Nasdaq OR IPO)",
        "query_fr": "(bourse OR actions OR CAC 40 OR marchés)",
    },
    "movies_tv": {
        "label": "Movies & TV",
        "query_en": "(movies OR cinema OR TV series OR streaming OR Netflix)",
        "query_fr": "(cinéma OR films OR séries TV OR streaming)",
    },
    "music": {
        "label": "Music",
        "query_en": "(music OR album OR songs OR concerts OR Billboard)",
        "query_fr": "(musique OR chansons OR album OR concerts)",
    },
    "travel": {
        "label": "Travel",
        "query_en": "(travel OR airlines OR tourism OR hotels OR destinations)",
        "query_fr": "(voyage OR tourisme OR aviation OR destinations)",
    },
    "food": {
        "label": "Food",
        "query_en": "(food OR restaurants OR cuisine OR chefs OR gastronomy)",
        "query_fr": "(gastronomie OR restaurants OR cuisine OR chefs)",
    },
    "shopping": {
        "label": "Shopping",
        "query_en": "(shopping OR retail OR deals OR e-commerce OR consumer)",
        "query_fr": "(shopping OR commerce OR promotions OR e-commerce)",
    },
    "weather": {
        "label": "Weather",
        "query_en": "(weather OR forecast OR storm OR heatwave OR climate)",
        "query_fr": "(météo OR prévisions OR tempête OR climat)",
    },
    "local": {
        "label": "Local",
        "query_en": "(local news OR city council OR community)",
        "query_fr": "(actualités locales OR mairie OR département)",
    },
}

WORLD_COUNTRIES = [
    {"code": "FR", "name": "France", "region": "Europe", "hl": "fr", "gl": "FR", "ceid": "FR:fr",
     "cities": ["Paris", "Nice", "Marseille", "Lyon", "Toulon", "Cannes", "Draguignan", "Aix-en-Provence", "Bordeaux", "Toulouse", "Lille", "Strasbourg", "Nantes"]},
    {"code": "DE", "name": "Germany", "region": "Europe", "hl": "de", "gl": "DE", "ceid": "DE:de",
     "cities": ["Berlin", "Munich", "Hamburg", "Frankfurt", "Cologne", "Stuttgart"]},
    {"code": "GB", "name": "United Kingdom", "region": "Europe", "hl": "en", "gl": "GB", "ceid": "GB:en",
     "cities": ["London", "Manchester", "Birmingham", "Edinburgh", "Bristol", "Leeds"]},
    {"code": "IT", "name": "Italy", "region": "Europe", "hl": "it", "gl": "IT", "ceid": "IT:it",
     "cities": ["Rome", "Milan", "Naples", "Turin", "Florence", "Venice"]},
    {"code": "ES", "name": "Spain", "region": "Europe", "hl": "es", "gl": "ES", "ceid": "ES:es",
     "cities": ["Madrid", "Barcelona", "Valencia", "Seville", "Bilbao", "Malaga"]},
    {"code": "CH", "name": "Switzerland", "region": "Europe", "hl": "fr", "gl": "CH", "ceid": "CH:fr",
     "cities": ["Zurich", "Geneva", "Basel", "Lausanne", "Bern"]},
    {"code": "US", "name": "United States", "region": "North America", "hl": "en", "gl": "US", "ceid": "US:en",
     "cities": ["New York", "San Francisco", "Los Angeles", "Seattle", "Chicago", "Austin", "Boston", "Miami", "Washington"]},
    {"code": "CA", "name": "Canada", "region": "North America", "hl": "en", "gl": "CA", "ceid": "CA:en",
     "cities": ["Toronto", "Vancouver", "Montreal", "Calgary", "Ottawa"]},
    {"code": "JP", "name": "Japan", "region": "Asia", "hl": "ja", "gl": "JP", "ceid": "JP:ja",
     "cities": ["Tokyo", "Osaka", "Kyoto", "Yokohama", "Fukuoka", "Sapporo"]},
    {"code": "KR", "name": "South Korea", "region": "Asia", "hl": "ko", "gl": "KR", "ceid": "KR:ko",
     "cities": ["Seoul", "Busan", "Incheon", "Daegu"]},
    {"code": "CN", "name": "China", "region": "Asia", "hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans",
     "cities": ["Shanghai", "Beijing", "Shenzhen", "Guangzhou", "Hangzhou", "Chengdu"]},
    {"code": "SG", "name": "Singapore", "region": "Asia", "hl": "en", "gl": "SG", "ceid": "SG:en",
     "cities": ["Singapore"]},
    {"code": "IN", "name": "India", "region": "Asia", "hl": "en", "gl": "IN", "ceid": "IN:en",
     "cities": ["Mumbai", "Bengaluru", "New Delhi", "Hyderabad", "Chennai"]},
    {"code": "AE", "name": "United Arab Emirates", "region": "Middle East", "hl": "en", "gl": "AE", "ceid": "AE:en",
     "cities": ["Dubai", "Abu Dhabi"]},
    {"code": "AU", "name": "Australia", "region": "Oceania", "hl": "en", "gl": "AU", "ceid": "AU:en",
     "cities": ["Sydney", "Melbourne", "Brisbane", "Perth"]},
    {"code": "BR", "name": "Brazil", "region": "South America", "hl": "pt-419", "gl": "BR", "ceid": "BR:pt-419",
     "cities": ["São Paulo", "Rio de Janeiro", "Brasília"]},
    {"code": "ZA", "name": "South Africa", "region": "Africa", "hl": "en", "gl": "ZA", "ceid": "ZA:en",
     "cities": ["Johannesburg", "Cape Town"]},
]

NATIONAL_MAINSTREAM_RSS = {
    "FR": [
        ("france24-en", "France 24 EN", "https://www.france24.com/en/rss", "en", "breaking"),
        ("franceinfo-fr", "franceinfo", "https://www.francetvinfo.fr/titres.rss", "fr", "breaking"),
        ("lemonde-fr", "Le Monde", "https://www.lemonde.fr/rss/une.xml", "fr", "finance"),
    ],
    "GB": [
        ("bbc-world", "BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml", "en", "breaking"),
        ("bbc-tech", "BBC Tech", "https://feeds.bbci.co.uk/news/technology/rss.xml", "en", "tech"),
        ("bbc-business", "BBC Business", "https://feeds.bbci.co.uk/news/business/rss.xml", "en", "finance"),
    ],
    "US": [
        ("npr-news", "NPR News", "https://feeds.npr.org/1001/rss.xml", "en", "breaking"),
        ("verge-rss", "The Verge", "https://www.theverge.com/rss/index.xml", "en", "tech"),
        ("cnbc-top", "CNBC Top News", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114", "en", "stocks"),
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
            data.setdefault("topic_cursor", 0)
            return data
    return {"sources": {}, "cursor": 0, "topic_cursor": 0}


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
            if any(city.lower() in low for city in c.get("cities", [])):
                return c
    return WORLD_COUNTRIES[0]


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


def get_city_catalog() -> list[dict]:
    catalog = []
    for c in WORLD_COUNTRIES:
        for city in c.get("cities", []):
            catalog.append({"city": city, "country": c["code"], "region": c["region"]})
    return catalog


def build_dual_channel_plan(
    static_sources: list[dict],
    local_city: str | None = None,
    local_region: str | None = None,
    local_country: str | None = None,
    rotation_batch: int = 4,
    topic_batch: int = 6,
    max_national: int = 48,
    max_local: int = 32,
) -> tuple[dict, list[dict], list[dict]]:
    state = load_dynamic_state()
    country_meta = find_country(local_country, local_region)

    national_pool: list[dict] = []
    local_pool: list[dict] = []

    for s in static_sources:
        if not s.get("enabled", True):
            continue
        if s.get("tier") == "L3":
            local_pool.append(s)
        else:
            national_pool.append(s)

    # 1. 国家主流 RSS
    for sid, name, url, lang, topic in NATIONAL_MAINSTREAM_RSS.get(country_meta["code"], []):
        national_pool.append(
            register_source(
                state,
                {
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
                    "max_items": 20,
                },
            )
        )

    # 2. 主题轮转动态建源（科技、实时、金融、股票、影视、音乐、旅游、AI、美食、购物、天气）
    topic_keys = [k for k in TOPICS.keys() if k != "local"]
    t_cursor = state.get("topic_cursor", 0) % len(topic_keys)
    selected_topics = [topic_keys[(t_cursor + i) % len(topic_keys)] for i in range(min(topic_batch, len(topic_keys)))]
    state["topic_cursor"] = (t_cursor + topic_batch) % len(topic_keys)

    for tk in selected_topics:
        t_cfg = TOPICS[tk]
        q_base = t_cfg["query_fr"] if country_meta["hl"] == "fr" else t_cfg["query_en"]
        query = f'"{country_meta["name"]}" {q_base}'
        national_pool.append(
            register_source(
                state,
                {
                    "id": _source_id(f"TOPIC:{country_meta['code']}:{tk}"),
                    "name": f"Auto GNews {country_meta['name']} · {t_cfg['label']}",
                    "tier": "L2",
                    "type": "rss",
                    "url": build_gnews_url(query, country_meta["hl"], country_meta["gl"], country_meta["ceid"]),
                    "region": country_meta["region"],
                    "country": country_meta["code"],
                    "admin1": None,
                    "city": None,
                    "topic": tk,
                    "lang": country_meta["hl"],
                    "max_items": 15,
                },
            )
        )

    # 3. 全球国家轮转 + 同国城市扩展
    total_c = len(WORLD_COUNTRIES)
    cursor = state.get("cursor", 0) % max(total_c, 1)
    for i in range(min(rotation_batch, total_c)):
        c = WORLD_COUNTRIES[(cursor + i) % total_c]
        national_pool.append(
            register_source(
                state,
                {
                    "id": _source_id(f"L2-ROT:{c['code']}"),
                    "name": f"Auto GNews {c['name']}",
                    "tier": "L2",
                    "type": "rss",
                    "url": build_gnews_url(f'"{c["name"]}"', c["hl"], c["gl"], c["ceid"]),
                    "region": c["region"],
                    "country": c["code"],
                    "admin1": None,
                    "city": None,
                    "topic": "breaking",
                    "lang": c["hl"],
                    "max_items": 12,
                },
            )
        )
        for city in c.get("cities", [])[:3]:
            local_pool.append(
                register_source(
                    state,
                    {
                        "id": _source_id(f"L3-CITY:{c['code']}:{city}"),
                        "name": f"Auto City: {city}",
                        "tier": "L3",
                        "type": "rss",
                        "url": build_gnews_url(f'"{city}"', c["hl"], c["gl"], c["ceid"]),
                        "region": c["region"],
                        "country": c["code"],
                        "admin1": None,
                        "city": city,
                        "topic": "local",
                        "lang": c["hl"],
                        "max_items": 10,
                    },
                )
            )
    state["cursor"] = (cursor + rotation_batch) % max(total_c, 1)

    # 4. 当前触发城市 + 同国城市池 + 大区/国家兜底
    target_cities = []
    if local_city:
        target_cities.append(local_city)
    for city in country_meta.get("cities", [])[:6]:
        if city.lower() not in {x.lower() for x in target_cities}:
            target_cities.append(city)

    for city in target_cities:
        q_city = f'"{city}"' + (f' OR "{local_region}"' if (city == local_city and local_region) else "")
        local_pool.append(
            register_source(
                state,
                {
                    "id": _source_id(f"L3:{country_meta['code']}:{city}"),
                    "name": f"Auto Local: {city}",
                    "tier": "L3",
                    "type": "rss",
                    "url": build_gnews_url(q_city, country_meta["hl"], country_meta["gl"], country_meta["ceid"]),
                    "region": country_meta["region"],
                    "country": country_meta["code"],
                    "admin1": local_region,
                    "city": city,
                    "topic": "local",
                    "lang": country_meta["hl"],
                    "max_items": 15,
                },
            )
        )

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