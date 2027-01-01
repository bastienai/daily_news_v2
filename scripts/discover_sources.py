import datetime as dt
import json
import os
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITES_PATH = os.path.join(ROOT, "config", "topic_sites.json")
LEDGER_PATH = os.path.join(ROOT, "config", "fetch_ledger.json")

SEED_DOMAINS: dict[str, list[str]] = {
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

DISCOVERY_QUERIES: dict[str, list[str]] = {
    "movies_tv": ["cinema films series actualites", "movies tv streaming news"],
    "music": ["musique albums concerts actualites", "music charts albums news"],
    "tech": ["technologie numerique actualites", "tech software news"],
    "ai": ["intelligence artificielle LLM", "artificial intelligence AI news"],
    "finance": ["economie banque finance", "economy central bank finance"],
    "stocks": ["bourse actions marches", "stock market earnings"],
    "travel": ["voyage tourisme airlines", "travel tourism news"],
    "food": ["gastronomie restaurants", "restaurants food guide"],
    "shopping": ["bons plans tests produits", "product reviews deals"],
    "weather": ["meteo previsions climat", "weather forecast climate"],
}

BLOCKED_DOMAINS = {
    "news.google.com",
    "google.com",
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "x.com",
    "twitter.com",
    "youtube.com",
}


def load_json(path: str, default: dict) -> dict:
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def probe_domains_from_gnews(
    queries: list[str], hl: str = "fr", gl: str = "FR", ceid: str = "FR:fr"
) -> list[str]:
    found: list[str] = []
    for q in queries:
        url = (
            "https://news.google.com/rss/search"
            f"?q={urllib.parse.quote_plus(q)}&hl={hl}&gl={gl}&ceid={urllib.parse.quote_plus(ceid)}"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                root = ET.fromstring(resp.read())
            for item in root.findall(".//item")[:25]:
                link = (item.findtext("link") or "").strip()
                host = urllib.parse.urlparse(link).netloc.lower().removeprefix("www.")
                if host and host not in BLOCKED_DOMAINS and "." in host:
                    found.append(host)
        except Exception:
            continue
    return list(dict.fromkeys(found))


def main() -> None:
    sites = load_json(SITES_PATH, {})
    ledger = load_json(LEDGER_PATH, {}).get("entries", {})
    now_ts = int(dt.datetime.now(dt.timezone.utc).timestamp())

    for topic, seeds in SEED_DOMAINS.items():
        bucket = sites.setdefault(
            topic,
            {
                "seeds": seeds,
                "active": list(seeds),
                "candidates": [],
                "scores": {},
                "health": {},
            },
        )
        bucket["seeds"] = seeds
        bucket.setdefault("health", {})
        bucket.setdefault("scores", {})

        discovered_fr = probe_domains_from_gnews(
            DISCOVERY_QUERIES.get(topic, [topic]), "fr", "FR", "FR:fr"
        )
        discovered_en = probe_domains_from_gnews(
            DISCOVERY_QUERIES.get(topic, [topic]), "en", "US", "US:en"
        )
        discovered = list(dict.fromkeys(discovered_fr[:8] + discovered_en[:6]))

        pool = list(
            dict.fromkeys(
                seeds
                + bucket.get("active", [])
                + bucket.get("candidates", [])
                + discovered
            )
        )
        scored: list[tuple[float, str]] = []

        for dom in pool:
            is_seed = dom in seeds
            is_new = dom in discovered and dom not in bucket.get("active", [])
            matched = [v for k, v in ledger.items() if v.get("topic") == topic and dom in k]
            stat = matched[0] if matched else {}
            fails = int(stat.get("fail_count", 0))
            hits = int(stat.get("last_count", 0))

            health = bucket["health"].setdefault(
                dom, {"empty_weeks": 0, "last_seen": now_ts}
            )
            if hits == 0 and not is_seed and not is_new:
                health["empty_weeks"] = int(health.get("empty_weeks", 0)) + 1
            else:
                health["empty_weeks"] = 0
                health["last_seen"] = now_ts

            if not is_seed and health["empty_weeks"] >= 4:
                continue

            score = (
                (25.0 if is_seed else 0.0)
                + min(hits, 25) * 1.2
                + (4.0 if is_new else 0.0)
                - fails * 10.0
                - health["empty_weeks"] * 6.0
            )
            bucket["scores"][dom] = round(score, 2)
            scored.append((score, dom))

        scored.sort(key=lambda x: (-x[0], x[1]))
        active = list(
            dict.fromkeys(seeds + [dom for _, dom in scored if dom not in seeds])
        )[:12]
        candidates = [dom for _, dom in scored if dom not in active][:20]

        bucket["active"] = active
        bucket["candidates"] = candidates
        bucket["updated_at"] = dt.datetime.now(dt.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    os.makedirs(os.path.dirname(SITES_PATH), exist_ok=True)
    with open(SITES_PATH, "w", encoding="utf-8") as f:
        json.dump(sites, f, ensure_ascii=False, indent=2, sort_keys=True)
    print(f"[DONE] updated {len(sites)} topics in {SITES_PATH}")


if __name__ == "__main__":
    main()