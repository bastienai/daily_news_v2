import hashlib
import json
import os
import time
from urllib.parse import quote_plus

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = (
    os.path.dirname(SCRIPT_DIR)
    if os.path.basename(SCRIPT_DIR) == "scripts"
    else SCRIPT_DIR
)
CONFIG_DIR = os.path.join(ROOT_DIR, "config")
DYNAMIC_SOURCES_PATH = os.path.join(CONFIG_DIR, "dynamic_sources.json")
TOPIC_SITES_PATH = os.path.join(CONFIG_DIR, "topic_sites.json")

TOPICS = {
    "breaking": {
        "label": "Breaking",
        "q_en": "(breaking news OR live updates)",
        "q_fr": "(alerte info OR en direct)",
    },
    "tech": {
        "label": "Tech",
        "q_en": "(technology OR software OR cybersecurity)",
        "q_fr": "(technologie OR numérique)",
    },
    "ai": {
        "label": "AI",
        "q_en": "(artificial intelligence OR LLM OR OpenAI OR Gemini)",
        "q_fr": "(intelligence artificielle OR IA)",
    },
    "finance": {
        "label": "Finance",
        "q_en": "(finance OR central bank OR economy)",
        "q_fr": "(finance OR économie OR banque)",
    },
    "stocks": {
        "label": "Stocks",
        "q_en": "(stocks OR Wall Street OR Nasdaq OR earnings)",
        "q_fr": "(bourse OR actions OR CAC 40)",
    },
    "movies_tv": {
        "label": "Movies & TV",
        "q_en": "(movies OR cinema OR TV series OR streaming)",
        "q_fr": "(cinéma OR films OR séries TV)",
    },
    "music": {
        "label": "Music",
        "q_en": "(music OR songs OR album OR concerts)",
        "q_fr": "(musique OR chansons OR album)",
    },
    "travel": {
        "label": "Travel",
        "q_en": "(travel OR tourism OR airlines OR hotels)",
        "q_fr": "(voyage OR tourisme OR aviation)",
    },
    "food": {
        "label": "Food",
        "q_en": "(food OR restaurants OR cuisine OR chefs)",
        "q_fr": "(gastronomie OR restaurants OR cuisine)",
    },
    "shopping": {
        "label": "Shopping",
        "q_en": "(shopping OR retail OR deals OR e-commerce)",
        "q_fr": "(shopping OR commerce OR promotions)",
    },
    "weather": {
        "label": "Weather",
        "q_en": "(weather OR forecast OR storm OR climate)",
        "q_fr": "(météo OR prévisions OR climat)",
    },
    "local": {
        "label": "Local",
        "q_en": "(local news OR city council)",
        "q_fr": "(actualités locales OR mairie)",
    },
}

DEFAULT_TOPIC_SITES: dict[str, list[str]] = {
    "movies_tv": ["allocine.fr", "imdb.com", "variety.com", "hollywoodreporter.com"],
    "music": ["billboard.com", "rollingstone.com", "pitchfork.com", "lesinrocks.com"],
    "tech": ["theverge.com", "arstechnica.com", "techcrunch.com", "numerama.com"],
    "ai": ["venturebeat.com", "huggingface.co", "01net.com", "techcrunch.com"],
    "finance": ["reuters.com", "lesechos.fr", "cnbc.com", "ft.com"],
    "stocks": ["finance.yahoo.com", "marketwatch.com", "boursorama.com", "investing.com"],
    "travel": ["lonelyplanet.com", "cntraveler.com", "lechotouristique.com", "skift.com"],
    "food": ["eater.com", "guide.michelin.com", "marmiton.org", "750g.com"],
    "shopping": ["wirecutter.com", "dealabs.com", "rtings.com", "quechoisir.org"],
    "weather": ["meteofrance.com", "accuweather.com", "weather.com", "ecmwf.int"],
}

# 可选：官方 YouTube 频道 Feed（免费无配额，适合音乐/影视补充）
YOUTUBE_CHANNEL_FEEDS: list[dict] = [
    {"name": "YouTube Music", "channel_id": "UC-9-kyTW8ZkZNDHQJ6FgpwQ", "topic": "music"},
    {"name": "YouTube Movies", "channel_id": "UClgRkhTG3ZKwrpcV0OJ7pWQ", "topic": "movies_tv"},
]

ADMIN_TREE = [
    {
        "code": "FR",
        "name": "France",
        "macro": "Europe",
        "hl": "fr",
        "gl": "FR",
        "ceid": "FR:fr",
        "mode1_top10": [
            "Paris", "Marseille", "Lyon", "Toulouse", "Nice",
            "Nantes", "Montpellier", "Strasbourg", "Bordeaux", "Lille",
        ],
        "admins": {
            "Île-de-France": ["Paris", "Versailles", "Boulogne-Billancourt"],
            "Provence-Alpes-Côte d'Azur": [
                "Marseille", "Nice", "Toulon", "Cannes",
                "Aix-en-Provence", "Salernes", "Draguignan",
            ],
            "Auvergne-Rhône-Alpes": ["Lyon", "Grenoble", "Saint-Étienne", "Annecy"],
            "Occitanie": ["Toulouse", "Montpellier", "Nîmes", "Perpignan"],
            "Grand Est": ["Strasbourg", "Reims", "Metz", "Nancy"],
            "Nouvelle-Aquitaine": ["Bordeaux", "Limoges", "Poitiers", "La Rochelle"],
            "Hauts-de-France": ["Lille", "Amiens", "Roubaix"],
            "Pays de la Loire": ["Nantes", "Angers", "Le Mans"],
            "Bretagne": ["Rennes", "Brest", "Quimper"],
            "Normandie": ["Rouen", "Le Havre", "Caen"],
        },
    },
    {
        "code": "ES",
        "name": "Spain",
        "macro": "Europe",
        "hl": "es",
        "gl": "ES",
        "ceid": "ES:es",
        "mode1_top10": [
            "Madrid", "Barcelona", "Valencia", "Seville", "Zaragoza",
            "Málaga", "Las Palmas", "Bilbao", "Murcia", "Valladolid",
        ],
        "admins": {
            "Community of Madrid": ["Madrid", "Móstoles", "Alcalá de Henares"],
            "Catalonia": ["Barcelona", "Hospitalet de Llobregat", "Badalona", "Tarragona"],
            "Valencian Community": ["Valencia", "Alicante", "Elche"],
            "Andalusia": ["Seville", "Málaga", "Córdoba", "Granada"],
            "Aragon": ["Zaragoza"],
            "Canary Islands": ["Las Palmas", "Santa Cruz de Tenerife"],
            "Basque Country": ["Bilbao", "San Sebastián", "Vitoria-Gasteiz"],
            "Region of Murcia": ["Murcia", "Cartagena"],
            "Castile and León": ["Valladolid", "Salamanca", "Burgos"],
        },
    },
    {
        "code": "IT",
        "name": "Italy",
        "macro": "Europe",
        "hl": "it",
        "gl": "IT",
        "ceid": "IT:it",
        "mode1_top10": [
            "Rome", "Milan", "Naples", "Turin", "Palermo",
            "Genoa", "Bologna", "Florence", "Bari", "Catania",
        ],
        "admins": {
            "Lazio": ["Rome", "Latina"],
            "Lombardy": ["Milan", "Brescia", "Bergamo", "Monza"],
            "Campania": ["Naples", "Salerno"],
            "Piedmont": ["Turin", "Novara"],
            "Sicily": ["Palermo", "Catania", "Messina"],
            "Liguria": ["Genoa", "La Spezia"],
            "Emilia-Romagna": ["Bologna", "Parma", "Modena"],
            "Tuscany": ["Florence", "Prato", "Livorno", "Pisa"],
            "Apulia": ["Bari", "Taranto", "Lecce"],
            "Veneto": ["Venice", "Verona", "Padua"],
        },
    },
    {
        "code": "DE",
        "name": "Germany",
        "macro": "Europe",
        "hl": "de",
        "gl": "DE",
        "ceid": "DE:de",
        "mode1_top10": [
            "Berlin", "Hamburg", "Munich", "Cologne", "Frankfurt",
            "Stuttgart", "Düsseldorf", "Leipzig", "Dortmund", "Essen",
        ],
        "admins": {
            "Berlin": ["Berlin"],
            "Hamburg": ["Hamburg"],
            "Bavaria": ["Munich", "Nuremberg", "Augsburg"],
            "North Rhine-Westphalia": ["Cologne", "Düsseldorf", "Dortmund", "Essen", "Bonn"],
            "Hesse": ["Frankfurt", "Wiesbaden"],
            "Baden-Württemberg": ["Stuttgart", "Mannheim", "Karlsruhe", "Freiburg"],
            "Saxony": ["Leipzig", "Dresden"],
            "Lower Saxony": ["Hanover", "Bremen"],
        },
    },
    {
        "code": "SE",
        "name": "Sweden",
        "macro": "Nordics",
        "hl": "sv",
        "gl": "SE",
        "ceid": "SE:sv",
        "mode1_top10": ["Stockholm", "Gothenburg", "Malmö", "Uppsala"],
        "admins": {
            "Stockholm County": ["Stockholm"],
            "Västra Götaland": ["Gothenburg"],
            "Skåne": ["Malmö", "Lund"],
            "Uppsala County": ["Uppsala"],
        },
    },
    {
        "code": "NO",
        "name": "Norway",
        "macro": "Nordics",
        "hl": "no",
        "gl": "NO",
        "ceid": "NO:no",
        "mode1_top10": ["Oslo", "Bergen", "Trondheim", "Stavanger"],
        "admins": {
            "Oslo": ["Oslo"],
            "Vestland": ["Bergen"],
            "Trøndelag": ["Trondheim"],
            "Rogaland": ["Stavanger"],
        },
    },
    {
        "code": "DK",
        "name": "Denmark",
        "macro": "Nordics",
        "hl": "da",
        "gl": "DK",
        "ceid": "DK:da",
        "mode1_top10": ["Copenhagen", "Aarhus", "Odense", "Aalborg"],
        "admins": {
            "Capital Region": ["Copenhagen"],
            "Central Denmark": ["Aarhus"],
            "Southern Denmark": ["Odense"],
            "North Denmark": ["Aalborg"],
        },
    },
    {
        "code": "FI",
        "name": "Finland",
        "macro": "Nordics",
        "hl": "fi",
        "gl": "FI",
        "ceid": "FI:fi",
        "mode1_top10": ["Helsinki", "Espoo", "Tampere", "Turku"],
        "admins": {
            "Uusimaa": ["Helsinki", "Espoo"],
            "Pirkanmaa": ["Tampere"],
            "Southwest Finland": ["Turku"],
        },
    },
]


def load_topic_sites() -> dict[str, list[str]]:
    merged = {k: list(v) for k, v in DEFAULT_TOPIC_SITES.items()}
    if os.path.exists(TOPIC_SITES_PATH):
        try:
            with open(TOPIC_SITES_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            for k, v in raw.items():
                active = v.get("active") if isinstance(v, dict) else v
                if isinstance(active, list) and active:
                    merged[k] = list(dict.fromkeys(active))
        except Exception:
            pass
    return merged


def build_gnews_url(query: str, hl: str, gl: str, ceid: str) -> str:
    return (
        f"https://news.google.com/rss/search"
        f"?q={quote_plus(query)}&hl={quote_plus(hl)}&gl={quote_plus(gl)}&ceid={quote_plus(ceid)}"
    )


def build_topic_site_query(
    topic_key: str,
    lang: str = "fr",
    scope: str | None = None,
    domains: list[str] | None = None,
) -> str:
    tcfg = TOPICS.get(topic_key, TOPICS["breaking"])
    q_topic = tcfg["q_fr"] if lang == "fr" else tcfg["q_en"]
    doms = domains or []
    site_expr = "(" + " OR ".join(f"site:{d}" for d in doms[:6]) + ")" if doms else ""
    parts = [p for p in [f'"{scope}"' if scope else "", site_expr, q_topic] if p]
    return " ".join(parts)


def _sid(key: str) -> str:
    return "dyn-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def load_dynamic_state() -> dict:
    if os.path.exists(DYNAMIC_SOURCES_PATH):
        with open(DYNAMIC_SOURCES_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("sources", {})
            data.setdefault("topic_cursor", 0)
            return data
    return {"sources": {}, "topic_cursor": 0}


def save_dynamic_state(state: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(DYNAMIC_SOURCES_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)


def get_admin_catalog() -> list[dict]:
    rows = []
    for c in ADMIN_TREE:
        for admin1, cities in c["admins"].items():
            for city in cities:
                rows.append(
                    {
                        "country": c["code"],
                        "country_name": c["name"],
                        "macro": c["macro"],
                        "admin1": admin1,
                        "city": city,
                        "is_top10": city in c["mode1_top10"],
                    }
                )
    return rows


def _find_country_by_code(code: str) -> dict:
    for c in ADMIN_TREE:
        if c["code"] == code:
            return c
    return ADMIN_TREE[0]


def _register(state: dict, src: dict) -> dict:
    sid = src["id"]
    cur = state["sources"].get(sid)
    if cur:
        cur.update(
            {
                k: v
                for k, v in src.items()
                if k not in {"fail_count", "last_fetched", "enabled"}
            }
        )
        cur.setdefault("fail_count", 0)
        cur.setdefault("last_fetched", 0)
        cur.setdefault("enabled", True)
        return cur
    src.setdefault("fail_count", 0)
    src.setdefault("last_fetched", 0)
    src.setdefault("enabled", True)
    state["sources"][sid] = src
    return src


def build_mode_plan(
    local_city: str | None = None,
    local_admin1: str | None = None,
    local_country: str | None = None,
) -> tuple[dict, str, list[dict], list[dict]]:
    state = load_dynamic_state()
    topic_sites = load_topic_sites()
    national_pool: list[dict] = []
    local_pool: list[dict] = []

    focused = bool(
        (local_city and local_city.strip()) or (local_admin1 and local_admin1.strip())
    )

    if focused:
        country = _find_country_by_code((local_country or "").strip().upper())
        if not local_country and local_admin1:
            for c in ADMIN_TREE:
                if any(local_admin1.lower() in a.lower() for a in c["admins"].keys()):
                    country = c
                    break
        if not local_country and local_city:
            for c in ADMIN_TREE:
                if any(
                    local_city.lower() == x.lower()
                    for cities in c["admins"].values()
                    for x in cities
                ):
                    country = c
                    break

        target_label = (local_city or local_admin1 or country["name"]).strip()
        scope = local_city or local_admin1

        for tk, tcfg in TOPICS.items():
            doms = topic_sites.get(tk, [])
            for lang, hl, gl, ceid in (
                (country["hl"], country["hl"], country["gl"], country["ceid"]),
                ("en", "en", "US", "US:en"),
            ):
                query = (
                    build_topic_site_query(tk, lang=lang, scope=scope, domains=doms)
                    if doms
                    else f'"{scope}" {tcfg["q_fr"] if lang == "fr" else tcfg["q_en"]}'
                )
                pool = local_pool if tk == "local" else national_pool
                pool.append(
                    _register(
                        state,
                        {
                            "id": _sid(f"M2:{country['code']}:{scope}:{tk}:{lang}"),
                            "name": f"Focus {target_label} · {tcfg['label']} ({lang})",
                            "tier": "L3" if tk == "local" else "L4",
                            "type": "rss",
                            "url": build_gnews_url(query, hl, gl, ceid),
                            "region": country["macro"],
                            "country": country["code"],
                            "admin1": local_admin1 or "",
                            "city": local_city or "",
                            "topic": tk,
                            "lang": lang,
                            "max_items": 20,
                        },
                    )
                )
        return state, "focused", national_pool[:48], local_pool[:24]

    fr = _find_country_by_code("FR")
    national_pool.append(
        _register(
            state,
            {
                "id": _sid("M1:FR:breaking"),
                "name": "France Live / Breaking",
                "tier": "L2",
                "type": "rss",
                "url": build_gnews_url(
                    '"France" (en direct OR alerte info OR breaking news)',
                    "fr", "FR", "FR:fr",
                ),
                "region": "Europe",
                "country": "FR",
                "admin1": "",
                "city": "",
                "topic": "breaking",
                "lang": "fr",
                "max_items": 25,
            },
        )
    )
    for city in fr["mode1_top10"]:
        local_pool.append(
            _register(
                state,
                {
                    "id": _sid(f"M1:FR:{city}"),
                    "name": f"FR Top10 · {city}",
                    "tier": "L3",
                    "type": "rss",
                    "url": build_gnews_url(f'"{city}" France', "fr", "FR", "FR:fr"),
                    "region": "Europe",
                    "country": "FR",
                    "admin1": next((k for k, v in fr["admins"].items() if city in v), ""),
                    "city": city,
                    "topic": "local",
                    "lang": "fr",
                    "max_items": 10,
                },
            )
        )

    for code in ("ES", "IT", "DE"):
        c = _find_country_by_code(code)
        for city in c["mode1_top10"]:
            local_pool.append(
                _register(
                    state,
                    {
                        "id": _sid(f"M1:{code}:{city}"),
                        "name": f"{code} Top10 · {city}",
                        "tier": "L3",
                        "type": "rss",
                        "url": build_gnews_url(
                            f'"{city}" {c["name"]}', c["hl"], c["gl"], c["ceid"]
                        ),
                        "region": "Europe",
                        "country": code,
                        "admin1": next((k for k, v in c["admins"].items() if city in v), ""),
                        "city": city,
                        "topic": "local",
                        "lang": c["hl"],
                        "max_items": 8,
                    },
                )
            )

    for code in ("SE", "NO", "DK", "FI"):
        c = _find_country_by_code(code)
        national_pool.append(
            _register(
                state,
                {
                    "id": _sid(f"M1:NORDIC:{code}"),
                    "name": f"Nordics · {c['name']}",
                    "tier": "L2",
                    "type": "rss",
                    "url": build_gnews_url(f'"{c["name"]}"', c["hl"], c["gl"], c["ceid"]),
                    "region": "Nordics",
                    "country": code,
                    "admin1": "",
                    "city": c["mode1_top10"][0],
                    "topic": "breaking",
                    "lang": c["hl"],
                    "max_items": 12,
                },
            )
        )

    # 全分类双语（FR + EN）+ 站点增强，避免单分类条数过少
    for tk, tcfg in TOPICS.items():
        if tk == "local":
            continue
        doms = topic_sites.get(tk, [])
        q_fr = build_topic_site_query(tk, lang="fr", scope="Europe", domains=doms[:3])
        q_en = build_topic_site_query(tk, lang="en", scope=None, domains=doms[1:5])
        national_pool.append(
            _register(
                state,
                {
                    "id": _sid(f"M1:TOPIC:{tk}:fr"),
                    "name": f"Digest · {tcfg['label']} (FR)",
                    "tier": "L4",
                    "type": "rss",
                    "url": build_gnews_url(q_fr, "fr", "FR", "FR:fr"),
                    "region": "Europe",
                    "country": "FR",
                    "admin1": "",
                    "city": "",
                    "topic": tk,
                    "lang": "fr",
                    "max_items": 25,
                },
            )
        )
        national_pool.append(
            _register(
                state,
                {
                    "id": _sid(f"M1:TOPIC:{tk}:en"),
                    "name": f"Digest · {tcfg['label']} (EN)",
                    "tier": "L4",
                    "type": "rss",
                    "url": build_gnews_url(q_en, "en", "US", "US:en"),
                    "region": "Europe",
                    "country": "FR",
                    "admin1": "",
                    "city": "",
                    "topic": tk,
                    "lang": "en",
                    "max_items": 25,
                },
            )
        )

    # YouTube 频道 Feed（音乐/影视无配额补充）
    for yc in YOUTUBE_CHANNEL_FEEDS:
        national_pool.append(
            _register(
                state,
                {
                    "id": _sid(f"YT:{yc['channel_id']}"),
                    "name": f"YT · {yc['name']}",
                    "tier": "L4",
                    "type": "rss",
                    "url": f"https://www.youtube.com/feeds/videos.xml?channel_id={yc['channel_id']}",
                    "region": "Europe",
                    "country": "FR",
                    "admin1": "",
                    "city": "",
                    "topic": yc["topic"],
                    "lang": "en",
                    "max_items": 15,
                },
            )
        )

    return state, "default_digest", national_pool[:64], local_pool[:48]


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