import hashlib
import json
import os
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

import feedparser
from langdetect import LangDetectException, detect

from config import MAX_ITEMS_PER_QUERY, MAX_ITEMS_PER_TOPIC, OUTPUT_FILE, TOPICS

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

ALLOWED_LANGS = {"zh", "en", "fr"}
CUSTOM_SOURCES_FILE = Path("data/custom_sources.json")


def clean_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", value).strip()


def normalize_lang(code: str) -> str:
    if not code:
        return "unknown"
    code = code.lower()
    if code.startswith("zh"):
        return "zh"
    if code.startswith("en"):
        return "en"
    if code.startswith("fr"):
        return "fr"
    return code


def detect_language(text: str) -> str:
    try:
        return normalize_lang(detect(text[:400])) if text else "unknown"
    except LangDetectException:
        return "unknown"


def parse_published_ts(published: str) -> float:
    if not published:
        return 0.0
    try:
        dt = parsedate_to_datetime(published)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def build_client():
    api_key = (
        os.getenv("LLM_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    ).strip()
    base_url = (
        os.getenv("LLM_BASE_URL")
        or os.getenv("OPENAI_BASE_URL")
        or ""
    ).strip()

    if not api_key or not OpenAI:
        return None

    kwargs = {"api_key": api_key}
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def process_text(title: str, raw_summary: str, lang: str, client, model: str) -> dict:
    need_fr = lang not in ALLOWED_LANGS
    fallback_summary = (raw_summary or title)[:400]

    if not client:
        return {
            "title": title,
            "summary": fallback_summary,
            "translated": False,
        }

    if need_fr:
        system_prompt = (
            "You are a news editor. The source is NOT in Chinese, English, or French. "
            "Translate BOTH the title and a 2-sentence core summary into French. "
            'Return ONLY valid JSON: {"title": "...", "summary": "..."}'
        )
    else:
        lang_label = {"zh": "Chinese", "en": "English", "fr": "French"}[lang]
        system_prompt = (
            f"You are a news editor. Keep the output strictly in {lang_label}. "
            "Keep the title concise and extract a 2-sentence core summary without translating to another language. "
            'Return ONLY valid JSON: {"title": "...", "summary": "..."}'
        )

    try:
        response = client.chat.completions.create(
            model=model,
            temperature=0.2,
            max_tokens=260,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": f"Title: {title}\nSummary: {(raw_summary or title)[:2000]}",
                },
            ],
        )
        content = (response.choices[0].message.content or "").strip()
        parsed = json.loads(content)
        return {
            "title": clean_text(parsed.get("title") or title),
            "summary": clean_text(parsed.get("summary") or fallback_summary),
            "translated": need_fr,
        }
    except Exception as error:
        print(f"AI processing failed ({lang}): {error}")
        return {
            "title": title,
            "summary": fallback_summary,
            "translated": False,
        }


def fetch_topic(topic: str, query: str, client, model: str, registry: dict):
    rss_url = (
        "https://news.google.com/rss/search?q="
        + quote(query)
        + "&hl=fr&gl=FR&ceid=FR:fr"
    )
    feed = feedparser.parse(rss_url)
    added = 0

    for entry in feed.entries[:MAX_ITEMS_PER_QUERY]:
        if added >= MAX_ITEMS_PER_TOPIC:
            break

        url = (entry.get("link") or "").strip()
        raw_title = clean_text(entry.get("title", ""))
        if not url or not raw_title:
            continue

        item_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        if item_id in registry:
            if topic not in registry[item_id]["topics"]:
                registry[item_id]["topics"].append(topic)
            continue

        raw_summary = clean_text(
            entry.get("summary") or entry.get("description") or raw_title
        )
        source = ""
        if isinstance(entry.get("source"), dict):
            source = clean_text(entry["source"].get("title", ""))
        if not source and " - " in raw_title:
            title_part, source_part = raw_title.rsplit(" - ", 1)
            raw_title, source = clean_text(title_part), clean_text(source_part)
        source = source or "Google Actualités"

        language = detect_language(f"{raw_title} {raw_summary}")
        processed = process_text(raw_title, raw_summary, language, client, model)

        published = entry.get("published", "")
        registry[item_id] = {
            "id": item_id,
            "title": processed["title"],
            "summary": processed["summary"],
            "url": url,
            "source": source,
            "language": language,
            "translated": processed["translated"],
            "published": published,
            "published_ts": parse_published_ts(published),
            "topic": topic,
            "topics": [topic],
        }
        added += 1

    return added


def load_custom_sources() -> list:
    if not CUSTOM_SOURCES_FILE.exists():
        return []
    try:
        return json.loads(CUSTOM_SOURCES_FILE.read_text(encoding="utf-8"))
    except Exception as error:
        print(f"Failed to load custom_sources.json: {error}")
        return []


def fetch_custom_source(src: dict, client, model: str, registry: dict) -> int:
    name = src.get("name", "Custom Source")
    topic = src.get("topic", "World")
    raw_url = (src.get("url") or "").strip()
    src_type = src.get("type", "rss").lower()
    if not raw_url:
        return 0

    if src_type == "site":
        domain = raw_url.replace("https://", "").replace("http://", "").split("/")[0]
        rss_url = (
            "https://news.google.com/rss/search?q="
            + quote(f"site:{domain}")
            + "&hl=fr&gl=FR&ceid=FR:fr"
        )
    else:
        rss_url = raw_url

    feed = feedparser.parse(rss_url)
    added = 0
    for entry in feed.entries[:MAX_ITEMS_PER_TOPIC]:
        url = (entry.get("link") or "").strip()
        raw_title = clean_text(entry.get("title", ""))
        if not url or not raw_title:
            continue

        item_id = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
        if item_id in registry:
            if topic not in registry[item_id]["topics"]:
                registry[item_id]["topics"].append(topic)
            continue

        raw_summary = clean_text(
            entry.get("summary") or entry.get("description") or raw_title
        )
        language = detect_language(f"{raw_title} {raw_summary}")
        processed = process_text(raw_title, raw_summary, language, client, model)
        published = entry.get("published", "")

        registry[item_id] = {
            "id": item_id,
            "title": processed["title"],
            "summary": processed["summary"],
            "url": url,
            "source": name,
            "language": language,
            "translated": processed["translated"],
            "published": published,
            "published_ts": parse_published_ts(published),
            "topic": topic,
            "topics": [topic],
            "is_custom": True,
        }
        added += 1
    return added


def main():
    client = build_client()
    model = (os.getenv("LLM_MODEL") or "gpt-4o-mini").strip()

    registry = {}
    for topic, query in TOPICS.items():
        print(f"Fetching: {topic}")
        try:
            count = fetch_topic(topic, query, client, model, registry)
            print(f"Added {count} items for {topic}")
        except Exception as error:
            print(f"Error fetching {topic}: {error}")

    for src in load_custom_sources():
        print(f"Fetching custom source: {src.get('name')}")
        try:
            count = fetch_custom_source(src, client, model, registry)
            print(f"Added {count} items from {src.get('name')}")
        except Exception as error:
            print(f"Error fetching {src.get('name')}: {error}")

    all_items = sorted(
        registry.values(),
        key=lambda item: item.get("published_ts", 0.0),
        reverse=True,
    )

    now_utc = datetime.now(timezone.utc)
    date_str = now_utc.strftime("%Y-%m-%d")

    output = {
        "updated_at": now_utc.isoformat(),
        "date": date_str,
        "total": len(all_items),
        "topics": list(TOPICS.keys()),
        "items": all_items,
    }

    out_path = Path(OUTPUT_FILE)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    history_dir = out_path.parent / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    (history_dir / f"{date_str}.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    dates = sorted(
        {p.stem for p in history_dir.glob("*.json") if p.stem != "index"},
        reverse=True,
    )[:30]
    (history_dir / "index.json").write_text(
        json.dumps({"dates": dates}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(f"Saved {len(all_items)} items to {out_path} and history/{date_str}.json")


if __name__ == "__main__":
    main()