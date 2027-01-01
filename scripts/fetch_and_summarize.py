import concurrent.futures
import datetime as dt
import hashlib
import html
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET

from geo_sources import (
    ROOT_DIR,
    build_dual_channel_plan,
    mark_source_result,
    save_dynamic_state,
)

SOURCES_PATH = os.path.join(ROOT_DIR, "config", "sources.json")
DATA_DIR = os.path.join(ROOT_DIR, "docs", "data")
HISTORY_DIR = os.path.join(DATA_DIR, "history")
CITIES_DIR = os.path.join(DATA_DIR, "cities")
LATEST_PATH = os.path.join(DATA_DIR, "latest.json")

MAX_TOTAL_ARTICLES = 300
HISTORY_MAX_DAYS = 7
REQUEST_TIMEOUT = 15

LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "").strip().rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "").strip()


def load_static_sources() -> list[dict]:
    if not os.path.exists(SOURCES_PATH):
        return []
    with open(SOURCES_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    return data.get("sources", [])


def strip_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", " ", text or "")
    clean = html.unescape(clean)
    return re.sub(r"\s+", " ", clean).strip()


def article_fingerprint(item: dict) -> str:
    title = re.sub(r"\W+", "", (item.get("title") or "").lower())
    url = (item.get("url") or