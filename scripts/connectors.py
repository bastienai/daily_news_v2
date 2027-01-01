import datetime as dt
import hashlib
import html
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
for _p in (ROOT_DIR, SCRIPT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def strip_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", " ", text or "")
    clean = html.unescape(clean)
    return re.sub(r"\s+", " ", clean).strip()


def fingerprint(url: str, title: str) -> str:
    norm_url = str(url or "").split("?")[0].lower()
    norm_title = re.sub(r"\W+", "", (title or "").lower())[:80]
    return hashlib.sha1(f"{norm_url}|{norm_title}".encode("utf-8")).hexdigest()[:16]


def get_by_path(obj: object, path: str | None) -> object:
    if not path:
        return obj
    cur = obj
    for part in str(path).split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
    return cur


def normalize_article(src: dict, raw: dict) -> dict | None:
    title = strip_html(str(raw.get("title") or ""))
    if not title:
        return None
    url = str(raw.get("url") or "").strip()
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    return {
        "id": fingerprint(url, title),
        "title": title,
        "summary": strip_html(str(raw.get("summary") or ""))[:360],
        "url": url,
        "source": str(raw.get("source") or src.get("name") or src.get("id") or "External"),
        "published_at": str(raw.get("published_at") or now_iso),
        "region": src.get("region") or "Europe",
        "country": src.get("country") or "FR",
        "admin1": src.get("admin1") or "",
        "city": src.get("city") or "",
        "topic": src.get("topic") or "breaking",
        "lang": src.get("lang") or "fr",
        "tier": src.get("tier") or "L3",
        "connector": src.get("type") or "rss",
    }


class BaseConnector(ABC):
    @abstractmethod
    def fetch(self, src: dict) -> list[dict]:
        raise NotImplementedError


class RssAtomConnector(BaseConnector):
    def fetch(self, src: dict) -> list[dict]:
        req = urllib.request.Request(
            src["url"],
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; DailyNewsBot/4.0)",
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
            },
        )
        with urllib.request.urlopen(req, timeout=14) as resp:
            raw_xml = resp.read()
        root = ET.fromstring(raw_xml)
        atom_ns = "{http://www.w3.org/2005/Atom}"
        nodes = root.findall(".//item") or root.findall(f".//{atom_ns}entry")
        out: list[dict] = []
        limit = int(src.get("max_items", 20))
        for node in nodes[:limit]:
            title = node.findtext("title") or node.findtext(f"{atom_ns}title") or ""
            link = (node.findtext("link") or "").strip()
            if not link:
                el = node.find(f"{atom_ns}link")
                if el is not None:
                    link = (el.attrib.get("href") or "").strip()
            summary = (
                node.findtext("description")
                or node.findtext(f"{atom_ns}summary")
                or node.findtext(f"{atom_ns}content")
                or ""
            )
            pub = (
                node.findtext("pubDate")
                or node.findtext(f"{atom_ns}published")
                or node.findtext(f"{atom_ns}updated")
                or ""
            )
            item = normalize_article(
                src,
                {"title": title, "url": link, "summary": summary, "published_at": pub},
            )
            if item:
                out.append(item)
        return out


class JsonApiConnector(BaseConnector):
    def fetch(self, src: dict) -> list[dict]:
        headers = {"User-Agent": "DailyNewsConnector/1.0", "Accept": "application/json"}
        auth = src.get("auth") or {}
        if auth.get("header") and auth.get("env"):
            val = os.getenv(auth["env"], "").strip()
            if val:
                headers[auth["header"]] = val
        for h_name, env_name in (src.get("headers_env") or {}).items():
            val = os.getenv(env_name, "").strip()
            if val:
                headers[h_name] = val
        req = urllib.request.Request(src["url"], headers=headers)
        with urllib.request.urlopen(req, timeout=14) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        mapping = src.get("mapping") or {}
        rows = get_by_path(payload, mapping.get("items_path"))
        if not isinstance(rows, list):
            rows = payload if isinstance(payload, list) else []
        out: list[dict] = []
        limit = int(src.get("max_items", 20))
        for r in rows[:limit]:
            if not isinstance(r, dict):
                continue
            item = normalize_article(
                src,
                {
                    "title": get_by_path(r, mapping.get("title", "title")),
                    "summary": get_by_path(r, mapping.get("summary", "summary")),
                    "url": get_by_path(r, mapping.get("url", "url")),
                    "published_at": get_by_path(r, mapping.get("published_at", "published_at")),
                    "source": get_by_path(r, mapping.get("source", "source")),
                },
            )
            if item:
                out.append(item)
        return out


class InboxPushConnector(BaseConnector):
    def fetch(self, src: dict) -> list[dict]:
        rel = src.get("inbox_path") or ""
        if not rel:
            return []
        path = rel if os.path.isabs(rel) else os.path.join(ROOT_DIR, rel)
        if not os.path.exists(path):
            return []
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        rows = payload.get("items") if isinstance(payload, dict) else payload
        out: list[dict] = []
        limit = int(src.get("max_items", 30))
        for r in (rows or [])[:limit]:
            if isinstance(r, dict):
                item = normalize_article(src, r)
                if item:
                    out.append(item)
        return out


REGISTRY: dict[str, BaseConnector] = {
    "rss": RssAtomConnector(),
    "atom": RssAtomConnector(),
    "bridge_json": JsonApiConnector(),
    "rest_api": JsonApiConnector(),
    "webhook_push": InboxPushConnector(),
}


def register_connector(connector_type: str, connector: BaseConnector) -> None:
    REGISTRY[connector_type] = connector


def fetch_with_fallback(src: dict) -> list[dict]:
    ctype = src.get("type", "rss")
    conn = REGISTRY.get(ctype)
    try:
        if conn is None:
            raise ValueError(f"Unsupported connector type: {ctype}")
        return conn.fetch(src)
    except Exception:
        fb = src.get("fallback")
        if not isinstance(fb, dict) or not fb:
            raise
        fb_src = {**src, **fb, "id": f"{src.get('id')}#fb"}
        fb_conn = REGISTRY.get(fb_src.get("type", "rss"))
        if fb_conn is None:
            raise
        return fb_conn.fetch(fb_src)