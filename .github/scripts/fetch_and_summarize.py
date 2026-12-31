import os
import json
import hashlib
import re
from datetime import datetime, timezone
from urllib.parse import quote

import feedparser
from langdetect import detect, LangDetectException

from config import TOPICS, MAX_ITEMS_PER_TOPIC, MAX_ITEMS_PER_QUERY, OUTPUT_FILE

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None


def clean_text(value):
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", value).strip()


def detect_language(text):
    try:
        return detect(text) if text else "unknown"
    except LangDetectException:
        return "unknown"


def summarize(text, client):
    if not client or not text:
        return text[:1000]

    try:
        response = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Summarize this news in French in 2 or 3 "
                        "clear sentences. Keep the facts accurate."
                    ),
                },
                {"role": "user", "content": text[:5000]},
            ],
            temperature=0.3,
            max_tokens=180,
        )
        return response.choices[0].message.content.strip()
    except Exception as error:
        print(f"AI summary failed: {error}")
        return text[:1000]


def fetch_topic(topic, query, client, seen):
    rss_url = (
        "https://news.google.com/rss/search?q="
        + quote(query)
        + "&hl=en-US&gl=US&ceid=US:en"
    )

    feed = feedparser.parse(rss_url)
    results = []

    for entry in feed.entries[:MAX_ITEMS_PER_QUERY]:
        url = entry.get("link", "")
        title = clean_text(entry.get("title", ""))

        if not url or not title:
            continue

        key = hashlib.sha256(url.encode("utf-8")).hexdigest()

        if key in seen:
            continue

        seen.add(key)

        raw_summary = clean_text(
            entry.get("summary", "")
            or entry.get("description", "")
            or title
        )

        language = detect_language(title + " " + raw_summary)

        source = ""
        if entry.get("source"):
            source = clean_text(
                entry.source.get("title", "")
            )

        if not source:
            source = "Google News"

        translated = False

        if client:
            summary = summarize(
                title + ". " + raw_summary,
                client,
            )
            translated = True
        else:
            summary = raw_summary[:1000]

        results.append({
            "title": title,
            "summary": summary,
            "url": url,
            "source": source,
            "language": language,
            "translated": translated,
            "published": entry.get("published", ""),
            "topic": topic,
        })

    return results


def main():
    api_key = os.getenv("OPENAI_API_KEY")

    client = None
    if api_key and OpenAI:
        client = OpenAI(api_key=api_key)

    all_items = []
    seen = set()

    for topic, query in TOPICS.items():
        print(f"Fetching: {topic}")

        try:
            items = fetch_topic(
                topic,
                query,
                client,
                seen,
            )

            all_items.extend(items[:MAX_ITEMS_PER_TOPIC])
            print(f"Found {len(items)} items for {topic}")

        except Exception as error:
            print(f"Error fetching {topic}: {error}")

    all_items.sort(
        key=lambda item: item.get("published", ""),
        reverse=True,
    )

    output = {
        "updated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "total": len(all_items),
        "items": all_items,
    }

    os.makedirs(
        os.path.dirname(OUTPUT_FILE),
        exist_ok=True,
    )

    with open(
        OUTPUT_FILE,
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            output,
            file,
            ensure_ascii=False,
            indent=2,
        )

    print(f"Saved {len(all_items)} news items")
    print(f"Output: {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
