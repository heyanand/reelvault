"""Instagram URL normalizer and Data Export (JSON / ZIP) parser."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

SHORTCODE_RE = re.compile(
    r"instagram\.com/(?:[^/]+/)?(?:reel|reels|p|tv)/([A-Za-z0-9_-]{5,32})",
    re.IGNORECASE,
)
SHARE_RE = re.compile(
    r"instagram\.com/share/(?:reel|p|tv)?/?([A-Za-z0-9_-]{5,40})",
    re.IGNORECASE,
)
URL_EXTRACT_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def fix_instagram_mojibake(text: str) -> str:
    """Fix Meta's UTF-8-as-Latin-1 encoding quirk in Instagram JSON exports."""
    if not text:
        return ""
    try:
        return text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return text


def normalize_instagram_url(raw_url: str) -> tuple[str, str] | None:
    """Return (shortcode_id, canonical_url) for a valid Instagram reel/post URL."""
    url = raw_url.strip().rstrip(".,;)")
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        if "instagram.com" in url:
            url = "https://" + url.lstrip("/")
        else:
            return None

    m = SHORTCODE_RE.search(url)
    if m:
        code = m.group(1)
        kind = "p" if "/p/" in url.lower() else "reel"
        return code, f"https://www.instagram.com/{kind}/{code}/"

    m_share = SHARE_RE.search(url)
    if m_share:
        code = f"SHARE_{m_share.group(1)}"
        return code, url.split("?")[0]

    parsed = urlparse(url)
    if "instagram.com" in (parsed.netloc or "").lower():
        clean = f"https://www.instagram.com{parsed.path.rstrip('/')}/"
        digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:12]
        return f"IG_{digest}", clean
    return None


def _timestamp_to_iso(ts: Any) -> str:
    if ts is None:
        return ""
    try:
        val = int(ts)
        if val > 10_000_000_000:
            val = val // 1000
        return datetime.fromtimestamp(val, tz=timezone.utc).replace(microsecond=0).isoformat()
    except (ValueError, TypeError, OSError):
        return str(ts) if isinstance(ts, str) else ""


def parse_saved_posts_json(payload: Any) -> list[dict[str, Any]]:
    """Parse Meta's saved_posts.json or generic JSON list of saved items."""
    items: list[dict[str, Any]] = []

    if isinstance(payload, dict):
        # Standard Instagram export: {"saved_saved_media": [...]}
        entries = payload.get("saved_saved_media")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                author = fix_instagram_mojibake(str(entry.get("title") or "")).strip()
                if author and not author.startswith("@"):
                    author = f"@{author}"
                smap = entry.get("string_map_data") or {}
                saved_obj = (
                    smap.get("Saved on")
                    or smap.get("Saved On")
                    or next(iter(smap.values()), {})
                )
                href = ""
                ts = None
                if isinstance(saved_obj, dict):
                    href = str(saved_obj.get("href") or "")
                    ts = saved_obj.get("timestamp")
                if not href:
                    slist = entry.get("string_list_data") or []
                    if slist and isinstance(slist[0], dict):
                        href = str(slist[0].get("href") or "")
                        ts = slist[0].get("timestamp")
                norm = normalize_instagram_url(href)
                if not norm:
                    continue
                code, canon_url = norm
                items.append(
                    {
                        "id": code,
                        "url": canon_url,
                        "author_handle": author,
                        "saved_at": _timestamp_to_iso(ts),
                        "collection": "Saved",
                        "source_type": "export",
                    }
                )
            return items

        # Collections file passed directly
        if "saved_saved_collections" in payload:
            return parse_saved_collections_json(payload)

    if isinstance(payload, list):
        for entry in payload:
            if isinstance(entry, str):
                norm = normalize_instagram_url(entry)
                if norm:
                    items.append(
                        {
                            "id": norm[0],
                            "url": norm[1],
                            "collection": "Saved",
                            "source_type": "export",
                        }
                    )
            elif isinstance(entry, dict):
                href = str(entry.get("url") or entry.get("href") or "")
                norm = normalize_instagram_url(href)
                if not norm:
                    continue
                items.append(
                    {
                        "id": entry.get("id") or norm[0],
                        "url": norm[1],
                        "author_handle": str(entry.get("author_handle") or entry.get("author") or ""),
                        "caption": str(entry.get("caption") or ""),
                        "collection": str(entry.get("collection") or "Saved"),
                        "saved_at": _timestamp_to_iso(entry.get("saved_at") or entry.get("timestamp")),
                        "thumbnail_url": str(entry.get("thumbnail_url") or ""),
                        "source_type": "export",
                    }
                )
    return items


def parse_saved_collections_json(payload: Any) -> list[dict[str, Any]]:
    """Parse Meta's saved_collections.json preserving collection names."""
    if not isinstance(payload, dict):
        return []
    entries = payload.get("saved_saved_collections")
    if not isinstance(entries, list):
        return []

    items: list[dict[str, Any]] = []
    current_collection = "Saved"

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = fix_instagram_mojibake(str(entry.get("title") or "")).strip()
        smap = entry.get("string_map_data") or {}

        # Case A: Collection header object (has Name with value, no href)
        name_obj = smap.get("Name")
        if isinstance(name_obj, dict) and name_obj.get("value") and not name_obj.get("href"):
            current_collection = fix_instagram_mojibake(str(name_obj["value"])).strip() or "Saved"
            continue

        # Case B: Item inside current collection
        href = ""
        ts = None
        author = ""
        for key in ("Name", "Saved on", "Added Time", "Media"):
            obj = smap.get(key)
            if isinstance(obj, dict):
                if obj.get("href") and not href:
                    href = str(obj["href"])
                if obj.get("value") and not author and key == "Name":
                    author = fix_instagram_mojibake(str(obj["value"])).strip()
                if obj.get("timestamp") and ts is None:
                    ts = obj["timestamp"]

        if not href:
            for obj in smap.values():
                if isinstance(obj, dict) and obj.get("href"):
                    href = str(obj["href"])
                    ts = ts or obj.get("timestamp")
                    break

        if not href:
            slist = entry.get("string_list_data") or []
            if slist and isinstance(slist[0], dict):
                href = str(slist[0].get("href") or "")
                ts = slist[0].get("timestamp")

        norm = normalize_instagram_url(href)
        if not norm:
            if title and not title.lower().startswith("collection"):
                current_collection = title
            continue

        code, canon_url = norm
        if author and not author.startswith("@"):
            author = f"@{author}"
        items.append(
            {
                "id": code,
                "url": canon_url,
                "author_handle": author,
                "saved_at": _timestamp_to_iso(ts),
                "collection": current_collection,
                "force_collection": current_collection != "Saved",
                "source_type": "export",
            }
        )
    return items


def parse_export_upload(filename: str, raw_bytes: bytes) -> list[dict[str, Any]]:
    """Parse an uploaded .json, .zip, or .txt Instagram saved export."""
    lower_name = (filename or "").lower()

    if lower_name.endswith(".zip") or zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        merged: dict[str, dict[str, Any]] = {}
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            names = zf.namelist()
            # First parse saved_posts.json, then overlay saved_collections.json
            post_files = [n for n in names if n.lower().endswith("saved_posts.json")]
            coll_files = [n for n in names if n.lower().endswith("saved_collections.json")]
            other_saved = [
                n for n in names
                if n.lower().endswith(".json")
                and "saved" in n.lower()
                and n not in post_files
                and n not in coll_files
            ]
            for path in post_files + other_saved:
                try:
                    data = json.loads(zf.read(path).decode("utf-8"))
                except Exception:
                    continue
                for item in parse_saved_posts_json(data):
                    merged[item["id"]] = item

            for path in coll_files:
                try:
                    data = json.loads(zf.read(path).decode("utf-8"))
                except Exception:
                    continue
                for item in parse_saved_collections_json(data):
                    if item["id"] in merged:
                        existing = merged[item["id"]]
                        if item.get("collection") and item["collection"] != "Saved":
                            existing["collection"] = item["collection"]
                            existing["force_collection"] = True
                        if item.get("author_handle") and not existing.get("author_handle"):
                            existing["author_handle"] = item["author_handle"]
                    else:
                        merged[item["id"]] = item
        return list(merged.values())

    text = raw_bytes.decode("utf-8", errors="replace").strip()
    if lower_name.endswith(".json") or text.startswith(("{", "[")):
        data = json.loads(text)
        return parse_saved_posts_json(data)

    # Fallback: plain text with Instagram URLs
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for match in URL_EXTRACT_RE.findall(text):
        norm = normalize_instagram_url(match)
        if norm and norm[0] not in seen:
            seen.add(norm[0])
            items.append(
                {
                    "id": norm[0],
                    "url": norm[1],
                    "collection": "Saved",
                    "source_type": "export",
                }
            )
    return items
