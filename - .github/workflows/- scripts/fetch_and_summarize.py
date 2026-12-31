#!/usr/bin/env python3
"""Fetch Google News RSS, deduplicate, process languages, and write latest.json."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import httpx
from langdetect import DetectorFactory, LangDetectException, detect
from openai import OpenAI

from config import CATEGORIES, rss_url

DetectorFactory.seed = 0
ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "data" / "latest.json"
MAX_ITEMS = max(1, int(os.getenv("MAX_ITEMS_PER_CATEGORY", "6")))
USER_AGENT = "DailyNewsDashboard/1.0 (+https://github.com/)"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("daily-news")


def clean_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = re.sub(r"\s+", " ", value).strip()
    return value


def canonical_url(url: str) -> str:
    try:
        parts = urlsplit(url)
        ignored = {"oc", "ved", "usg", "hl", "gl", "ceid", "utm_source", "utm_medium", "utm_campaign"}
        query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() not in ignored]
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), urlencode(query), ""))
    except Exception:
        return url.strip()


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="ignore")).hexdigest()


def detect_language(title: str, summary: str) -> str:
    sample = f"{title}. {summary}".strip()
    if len(sample) < 12:
        return "unknown"
    try:
        lang = detect(sample)
        return lang if lang in {"zh-cn", "zh-tw", "zh", "en", "fr"} else lang.split("-")[0]
    except LangDetectException:
        return "unknown"


def parse_date(entry: Any) -> str | None:
    raw = getattr(entry, "published", None) or getattr(entry, "updated", None)
    if not raw:
        return None
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except Exception:
        return None


def source_name(entry: Any) -> str:
    source = getattr(entry, "source", None)
    if source and getattr(source, "title", None):
        return clean_text(source.title)
    # Google News RSS titles commonly end with " - Publisher".
    title = clean_text(getattr(entry, "title", ""))
    if " - " in title:
        return title.rsplit(" - ", 1)[-1].strip()
    return "Google News"


def make_client() -> OpenAI | None:
    key = os.getenv("LLM_API_KEY", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "").strip() or None
    if not key:
        log.info("LLM_API_KEY not configured; using RSS fallback.")
        return None
    kwargs: dict[str, Any] = {"api_key": key, "timeout": 35.0, "max_retries": 1}
    if base_url:
        kwargs["base_url"] = base_url
    return OpenAI(**kwargs)


def process_with_llm(client: OpenAI | None, title: str, summary: str, language: str) -> tuple[str, str, bool, str]:
    """Return display title, summary, translated flag, and original language."""
    if language == "unknown":
        return title, summary[:500], False, language
    if client is None:
        return title, summary[:500], False, language

    model = os.getenv("LLM_MODEL", "").strip()
    if not model:
        log.warning("LLM_MODEL missing; using RSS fallback.")
        return title, summary[:500], False, language

    target_rule = (
        "The source language is not Chinese, English, or French. Translate both title and summary into French."
        if language not in {"zh-cn", "zh-tw", "zh", "en", "fr"}
        else "Keep the original language. Do not translate."
    )
    prompt = f"""You are a careful news editor. Use only facts in the supplied RSS text.
{target_rule}
Write one concise summary (maximum about 60 Chinese characters, or one short sentence in English/French).
Do not invent details. Return valid JSON only with keys title, summary.
Source language: {language}
Title: {title}
RSS excerpt: {summary}
"""
    try:
        response = client.chat.completions.create(
            model=model,
            temperature=0.1,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "Return a JSON object with string fields title and summary."},
                {"role": "user", "content": prompt},
            ],
        )
        payload = json.loads(response.choices[0].message.content or "{}")
        out_title = clean_text(str(payload.get("title", ""))) or title
        out_summary = clean_text(str(payload.get("summary", ""))) or summary[:500]
        translated = language not in {"zh-cn", "zh-tw", "zh", "en", "fr"}
        return out_title, out_summary, translated, language
    except Exception as exc:
        log.warning("LLM processing failed; RSS fallback used: %s", exc)
        return title, summary[:500], False, language


def fetch_category(category: dict[str, Any], client: OpenAI | None) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for query in category["queries"]:
        url = rss_url(query, category["hl"], category["gl"], category["ceid"])
        try:
            response = httpx.get(url, timeout=20.0, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
            response.raise_for_status()
            feed = feedparser.parse(response.content)
            for entry in feed.entries[:30]:
                raw_title = clean_text(getattr(entry, "title", ""))
                raw_summary = clean_text(getattr(entry, "summary", "") or getattr(entry, "description", ""))
                link = canonical_url(getattr(entry, "link", "") or "")
                if not raw_title or not link:
                    continue
                # Strip the trailing publisher suffix from the visible headline where possible.
                visible_title = raw_title.rsplit(" - ", 1)[0] if " - " in raw_title else raw_title
                language = detect_language(visible_title, raw_summary)
                display_title, display_summary, translated, original_language = process_with_llm(
                    client, visible_title, raw_summary, language
                )
                candidates.append({
                    "id": digest(link + "|" + visible_title)[:20],
                    "category": category["id"],
                    "title": display_title,
                    "summary": display_summary or "RSS 暂未提供摘要。",
                    "language": "fr" if translated else language,
                    "original_language": original_language,
                    "translated": translated,
                    "source_name": source_name(entry),
                    "source_url": link,
                    "published_at": parse_date(entry),
                    "collected_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                    "processing_status": "translated" if translated else ("rss_fallback" if client is None else "processed_or_fallback"),
                })
        except Exception as exc:
            log.warning("RSS query failed (%s): %s", query, exc)
        time.sleep(0.15)

    # Deduplicate by canonical URL, then normalized visible title.
    unique: dict[str, dict[str, Any]] = {}
    for item in candidates:
        title_key = re.sub(r"[\W_]+", "", item["title"].lower())
        key = digest(item["source_url"]) if item["source_url"] else digest(title_key)
        if key not in unique:
            unique[key] = item
        else:
            old = unique[key]
            if (item.get("published_at") or "") > (old.get("published_at") or ""):
                unique[key] = item

    items = list(unique.values())
    items.sort(key=lambda x: x.get("published_at") or "", reverse=True)
    return items[:MAX_ITEMS]


def main() -> int:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    previous: dict[str, Any] | None = None
    if OUTPUT.exists():
        try:
            previous = json.loads(OUTPUT.read_text(encoding="utf-8"))
        except Exception:
            previous = None

    client = make_client()
    all_items: list[dict[str, Any]] = []
    category_results: list[dict[str, Any]] = []

    for category in CATEGORIES:
        log.info("Fetching category: %s", category["name"])
        items = fetch_category(category, client)
        category_results.append({"id": category["id"], "name": category["name"], "count": len(items)})
        all_items.extend(items)

    # Global deduplication: a story should appear in only one category.
    seen_urls: set[str] = set()
    final_items: list[dict[str, Any]] = []
    for item in sorted(all_items, key=lambda x: x.get("published_at") or "", reverse=True):
        if item["source_url"] in seen_urls:
            continue
        seen_urls.add(item["source_url"])
        final_items.append(item)

    if not final_items:
        log.error("No news was fetched. Preserving previous valid data.")
        if previous and isinstance(previous.get("items"), list) and previous["items"]:
            return 0
        # First-run empty but valid structure; workflow can still publish an empty state.
        final_items = []

    counts = {c["id"]: 0 for c in CATEGORIES}
    for item in final_items:
        counts[item["category"]] = counts.get(item["category"], 0) + 1
    category_results = [
        {"id": c["id"], "name": c["name"], "count": counts.get(c["id"], 0)}
        for c in CATEGORIES
    ]

    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "total": len(final_items),
        "categories": category_results,
        "items": final_items,
    }
    tmp = OUTPUT.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(OUTPUT)
    log.info("Wrote %d news items to %s", len(final_items), OUTPUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
