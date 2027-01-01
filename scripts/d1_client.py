import json
import os
import sys
import urllib.request

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)
for _p in (ROOT_DIR, SCRIPT_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _cfg() -> tuple[str, str]:
    url = (os.getenv("WORKER_URL") or "").strip().rstrip("/")
    key = (os.getenv("WORKER_TRIGGER_KEY") or "").strip()
    return url, key


def fetch_active_sources_from_d1() -> list[dict]:
    url, key = _cfg()
    if not url or not key:
        return []
    req = urllib.request.Request(
        f"{url}/internal/sources",
        headers={"X-Trigger-Key": key, "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        rows = data.get("sources") or []
        out: list[dict] = []
        for r in rows:
            raw_cfg = r.get("config_json")
            if isinstance(raw_cfg, dict):
                cfg = raw_cfg
            else:
                try:
                    cfg = json.loads(raw_cfg or "{}")
                except Exception:
                    cfg = {}
            out.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "type": r.get("type") or "rss",
                    "status": r.get("status") or "active",
                    "priority": int(r.get("priority") or 2),
                    "topic": r.get("topic") or "breaking",
                    "country": r.get("country") or "FR",
                    "region": r.get("region") or "Europe",
                    "lang": r.get("lang") or "fr",
                    "url": r["url"],
                    "ttl_seconds": int(r.get("ttl_seconds") or 7200),
                    "max_items": int(r.get("max_items") or 20),
                    "auth": cfg.get("auth"),
                    "headers_env": cfg.get("headers_env"),
                    "mapping": cfg.get("mapping"),
                    "fallback": cfg.get("fallback"),
                    "inbox_path": cfg.get("inbox_path"),
                    "config": cfg,
                }
            )
        return out
    except Exception as exc:
        print(f"[D1][WARN] fetch_active_sources failed: {exc}")
        return []


def upsert_source_to_d1(entry: dict) -> None:
    url, key = _cfg()
    if not url or not key:
        return
    payload = json.dumps({"source": entry}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/internal/sources",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "X-Trigger-Key": key},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            print(f"[D1] upserted {entry['id']} status={resp.status}")
    except Exception as exc:
        print(f"[D1][WARN] upsert failed: {exc}")


def sync_ledger_to_d1(entries: dict[str, dict]) -> None:
    url, key = _cfg()
    if not url or not key or not entries:
        return
    rows = [
        {
            "source_id": sid,
            "last_fetched_at": int(v.get("last_fetched_at", 0)),
            "expires_at": int(v.get("expires_at", 0)),
            "fail_count": int(v.get("fail_count", 0)),
            "last_count": int(v.get("last_count", 0)),
            "last_error": str(v.get("last_error", ""))[:300],
        }
        for sid, v in list(entries.items())[:200]
    ]
    payload = json.dumps({"entries": rows}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/internal/ledger",
        data=payload,
        method="POST",
        headers={"Content-Type": "application/json", "X-Trigger-Key": key},
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            print(f"[D1] ledger synced={len(rows)} status={resp.status}")
    except Exception as exc:
        print(f"[D1][WARN] ledger sync failed: {exc}")