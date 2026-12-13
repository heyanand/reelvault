"""Background reel downloader (yt-dlp) and Gemini 4 Hydrogen multimodal video analyzer."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

import httpx

from .config import Settings, normalize_thinking_level
from .db import ReelRepository
from .embeddings import EmbeddingService, build_document_text, pack_vector

logger = logging.getLogger(__name__)

ANALYSIS_PROMPT = """You are indexing a saved Instagram Reel for a personal semantic & keyword search vault.
Carefully watch and listen to the entire video, read all on-screen text overlays/subtitles, and review the Instagram caption.

Return ONLY valid JSON matching this exact schema:
{
  "title": "Concise, descriptive 5-10 word title summarizing the reel",
  "summary": "2-3 sentence summary explaining the core topic, tips, recipe, product, or place shown",
  "transcript": "Full spoken dialogue or narration transcript (empty string if music-only)",
  "on_screen_text": "All readable text overlays, recipe measurements, steps, store/product names, or captions shown in the video",
  "visual_description": "Detailed description of visible scenes, ingredients, outfits, exercises, products, decor, or locations",
  "tags": ["6 to 10 lowercase searchable topic/entity keywords"],
  "key_moments": [
    {"timestamp": "0:04", "description": "Short description of what happens at this moment"}
  ],
  "suggested_collection": "Short 1-2 word category like Quick Dinners, Home & Decor, Travel, Skincare, Workouts, Fashion, or Saved"
}

Be accurate, concrete, and include specific names, measurements, brands, ingredients, and places so the user can find this reel later by memory.
"""


def build_gemini_analysis_config(thinking_level: str):
    """Construct GenerateContentConfig compliant with Gemini 4 Hydrogen."""
    from google.genai import types

    normalized = normalize_thinking_level(thinking_level)
    level_map = {
        "low": types.ThinkingLevel.LOW,
        "medium": types.ThinkingLevel.MEDIUM,
        "high": types.ThinkingLevel.HIGH,
        "xhigh": types.ThinkingLevel.XHIGH,
    }
    # Gemini 4 Hydrogen uses thinking_level (low/medium/high/xhigh) and ignores
    # legacy sampling params (temperature/top_p/top_k); omit them cleanly.
    return types.GenerateContentConfig(
        response_mime_type="application/json",
        thinking_config=types.ThinkingConfig(thinking_level=level_map[normalized]),
    )


def _download_reel_sync(
    url: str,
    reel_id: str,
    settings: Settings,
) -> dict[str, Any]:
    """Download reel video + metadata via yt-dlp."""
    import yt_dlp

    settings.ensure_dirs()
    out_template = str(settings.videos_dir / f"{reel_id}.%(ext)s")
    ydl_opts: dict[str, Any] = {
        "outtmpl": out_template,
        "format": "mp4[height<=720]/best[ext=mp4]/best",
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "socket_timeout": 25,
        "retries": 2,
    }
    cookies_path = settings.resolved_cookies_path
    if cookies_path is not None:
        ydl_opts["cookiefile"] = str(cookies_path)

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        video_file = Path(ydl.prepare_filename(info))
        if not video_file.exists():
            alt = settings.videos_dir / f"{reel_id}.mp4"
            if alt.exists():
                video_file = alt

    thumb_local_url = ""
    remote_thumb = info.get("thumbnail") or ""
    if remote_thumb:
        try:
            resp = httpx.get(remote_thumb, timeout=15.0, follow_redirects=True)
            if resp.status_code == 200 and resp.content:
                thumb_path = settings.thumbs_dir / f"{reel_id}.jpg"
                thumb_path.write_bytes(resp.content)
                thumb_local_url = f"/media/thumbs/{reel_id}.jpg"
        except Exception as exc:
            logger.debug("Thumbnail cache skipped for %s: %s", reel_id, exc)

    uploader = (info.get("uploader_id") or info.get("channel") or info.get("uploader") or "").strip()
    if uploader and not uploader.startswith("@"):
        uploader = f"@{uploader}"

    return {
        "video_path": str(video_file) if video_file.exists() else "",
        "caption": (info.get("description") or info.get("title") or "").strip(),
        "author_handle": uploader,
        "author_name": (info.get("uploader") or "").strip(),
        "duration_sec": info.get("duration"),
        "thumbnail_url": thumb_local_url or remote_thumb,
    }


def _analyze_with_gemini_sync(
    video_path: Path | None,
    caption: str,
    author_handle: str,
    settings: Settings,
    thinking_level: str,
) -> dict[str, Any]:
    """Send reel video + caption to Gemini 4 Hydrogen for structured multimodal extraction."""
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=settings.gemini_api_key)
    uploaded_file = None
    try:
        contents: list[Any] = []
        if video_path and video_path.exists():
            size_mb = video_path.stat().st_size / (1024 * 1024)
            if size_mb <= 15.0:
                contents.append(
                    types.Part.from_bytes(
                        data=video_path.read_bytes(),
                        mime_type="video/mp4",
                    )
                )
            else:
                uploaded_file = client.files.upload(file=str(video_path))
                for _ in range(30):
                    file_info = client.files.get(name=uploaded_file.name)
                    state_name = getattr(
                        getattr(file_info, "state", None),
                        "name",
                        str(getattr(file_info, "state", "")),
                    )
                    if "ACTIVE" in state_name:
                        break
                    if "FAILED" in state_name:
                        raise RuntimeError("Gemini file processing failed for video.")
                    time.sleep(1.5)
                contents.append(uploaded_file)

        context_text = (
            f"{ANALYSIS_PROMPT}\n\n"
            f"Instagram Creator: {author_handle or 'Unknown'}\n"
            f"Instagram Caption:\n{caption or '(No caption available)'}"
        )
        contents.append(context_text)

        config = build_gemini_analysis_config(thinking_level)
        response = client.models.generate_content(
            model=settings.gemini_model,
            contents=contents,
            config=config,
        )
        raw_text = (response.text or "").strip()
        parsed = json.loads(raw_text)
        return {
            "title": str(parsed.get("title") or "").strip(),
            "summary": str(parsed.get("summary") or "").strip(),
            "transcript": str(parsed.get("transcript") or "").strip(),
            "on_screen_text": str(parsed.get("on_screen_text") or "").strip(),
            "visual_description": str(parsed.get("visual_description") or "").strip(),
            "tags": [str(t).strip().lower() for t in (parsed.get("tags") or []) if str(t).strip()][:12],
            "key_moments": [
                {
                    "timestamp": str(m.get("timestamp") or "0:00"),
                    "description": str(m.get("description") or "").strip(),
                }
                for m in (parsed.get("key_moments") or [])
                if isinstance(m, dict) and m.get("description")
            ][:8],
            "suggested_collection": str(parsed.get("suggested_collection") or "").strip(),
        }
    finally:
        if uploaded_file is not None:
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception:
                pass


class ReelProcessor:
    """Async background worker that fetches and analyzes queued reels."""

    def __init__(
        self,
        repo: ReelRepository,
        embedder: EmbeddingService,
        settings: Settings,
    ):
        self.repo = repo
        self.embedder = embedder
        self.settings = settings
        self._queue: asyncio.Queue[tuple[str, str | None]] = asyncio.Queue()
        self._queued_ids: set[str] = set()
        self._workers: list[asyncio.Task] = []
        self._running = False

    def get_thinking_level(self) -> str:
        stored = self.repo.get_setting("gemini_thinking_level")
        if stored:
            try:
                return normalize_thinking_level(stored)
            except ValueError:
                pass
        return self.settings.gemini_thinking_level

    def set_thinking_level(self, level: str) -> str:
        normalized = normalize_thinking_level(level)
        self.repo.set_setting("gemini_thinking_level", normalized)
        return normalized

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        for i in range(self.settings.max_concurrent_jobs):
            task = asyncio.create_task(self._worker_loop(i), name=f"reel-worker-{i}")
            self._workers.append(task)

    async def stop(self) -> None:
        self._running = False
        for task in self._workers:
            task.cancel()
        if self._workers:
            await asyncio.gather(*self._workers, return_exceptions=True)
        self._workers.clear()

    def enqueue(self, reel_id: str, *, thinking_level: str | None = None) -> bool:
        if reel_id in self._queued_ids:
            return False
        lvl = normalize_thinking_level(thinking_level) if thinking_level else None
        self._queued_ids.add(reel_id)
        self._queue.put_nowait((reel_id, lvl))
        return True

    async def _worker_loop(self, worker_idx: int) -> None:
        logger.info("Reel processor worker %d started", worker_idx)
        while self._running:
            try:
                reel_id, override_level = await self._queue.get()
            except asyncio.CancelledError:
                break
            try:
                await self.process_reel(reel_id, thinking_level=override_level)
            except Exception as exc:
                logger.exception("Unhandled error processing reel %s: %s", reel_id, exc)
            finally:
                self._queued_ids.discard(reel_id)
                self._queue.task_done()

    async def process_reel(self, reel_id: str, *, thinking_level: str | None = None) -> None:
        reel = self.repo.get_reel(reel_id)
        if not reel or reel.get("source_type") == "demo":
            return

        effective_level = normalize_thinking_level(thinking_level) if thinking_level else self.get_thinking_level()

        if reel.get("thumbnail_url", "").startswith(("http://", "https://")):
            await self._cache_thumbnail(reel_id, reel["thumbnail_url"])

        # Step 1: Download video & metadata via yt-dlp
        self.repo.upsert_reel({"id": reel_id, "url": reel["url"], "status": "downloading", "error_message": ""})
        video_path: Path | None = None
        dl_error = ""
        try:
            dl = await asyncio.to_thread(_download_reel_sync, reel["url"], reel_id, self.settings)
            if dl.get("video_path"):
                video_path = Path(dl["video_path"])
            self.repo.upsert_reel(
                {
                    "id": reel_id,
                    "url": reel["url"],
                    "caption": dl.get("caption") or reel.get("caption", ""),
                    "author_handle": dl.get("author_handle") or reel.get("author_handle", ""),
                    "author_name": dl.get("author_name") or reel.get("author_name", ""),
                    "duration_sec": dl.get("duration_sec"),
                    "thumbnail_url": dl.get("thumbnail_url") or reel.get("thumbnail_url", ""),
                    "video_path": str(video_path) if (video_path and self.settings.keep_video_files) else "",
                }
            )
        except Exception as exc:
            dl_error = str(exc)
            logger.warning("yt-dlp failed for %s: %s", reel_id, dl_error)

        reel = self.repo.get_reel(reel_id) or reel

        # Step 2: Analyze video + caption with Gemini 4 Hydrogen if API key is configured
        try:
            if self.settings.has_gemini and (video_path or reel.get("caption")):
                self.repo.upsert_reel({"id": reel_id, "url": reel["url"], "status": "analyzing"})
                analysis = await asyncio.to_thread(
                    _analyze_with_gemini_sync,
                    video_path,
                    reel.get("caption", ""),
                    reel.get("author_handle", ""),
                    self.settings,
                    effective_level,
                )
                update_payload: dict[str, Any] = {
                    "id": reel_id,
                    "url": reel["url"],
                    "title": analysis["title"],
                    "summary": analysis["summary"],
                    "transcript": analysis["transcript"],
                    "on_screen_text": analysis["on_screen_text"],
                    "visual_description": analysis["visual_description"],
                    "tags": analysis["tags"],
                    "key_moments": analysis["key_moments"],
                    "status": "indexed",
                    "error_message": (
                        "Caption-only analysis (Instagram video download needed cookies.txt)"
                        if dl_error and not video_path
                        else ""
                    ),
                }
                if (
                    reel.get("collection") in ("", "Saved")
                    and analysis.get("suggested_collection")
                    and analysis["suggested_collection"] != "Saved"
                ):
                    update_payload["collection"] = analysis["suggested_collection"]

                self.repo.upsert_reel(update_payload)
            else:
                has_text = bool(reel.get("caption") or reel.get("notes") or reel.get("title"))
                if has_text:
                    fallback_title = reel.get("title") or reel.get("caption", "").splitlines()[0][:72]
                    note_msg = (
                        "Indexed caption/metadata locally. Add GEMINI_API_KEY in .env to analyze video with Gemini 4 Hydrogen."
                        if not self.settings.has_gemini
                        else ""
                    )
                    self.repo.upsert_reel(
                        {
                            "id": reel_id,
                            "url": reel["url"],
                            "title": fallback_title,
                            "status": "indexed",
                            "error_message": note_msg,
                        }
                    )
                else:
                    msg = (
                        f"Could not download reel ({dl_error[:180]}). Add Instagram cookies.txt or sync via the Chrome extension."
                        if dl_error
                        else "Add GEMINI_API_KEY to analyze video content with Gemini 4 Hydrogen, or add a caption/note."
                    )
                    self.repo.upsert_reel(
                        {
                            "id": reel_id,
                            "url": reel["url"],
                            "status": "error" if dl_error else "pending",
                            "error_message": msg,
                        }
                    )

            # Step 3: Build & store search embedding
            latest = self.repo.get_reel(reel_id)
            if latest:
                doc_text = build_document_text(latest)
                if doc_text.strip():
                    vec, model_name = await asyncio.to_thread(self.embedder.embed_document, doc_text)
                    self.repo.upsert_reel(
                        {
                            "id": reel_id,
                            "url": latest["url"],
                            "embedding": pack_vector(vec),
                            "embedding_model": model_name,
                        }
                    )
        except Exception as exc:
            logger.exception("Analysis failed for %s: %s", reel_id, exc)
            self.repo.upsert_reel(
                {
                    "id": reel_id,
                    "url": reel["url"],
                    "status": "error",
                    "error_message": f"Analysis error: {str(exc)[:220]}",
                }
            )
        finally:
            if video_path and video_path.exists() and not self.settings.keep_video_files:
                try:
                    video_path.unlink()
                except OSError:
                    pass

    async def _cache_thumbnail(self, reel_id: str, remote_url: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                resp = await client.get(remote_url)
                if resp.status_code == 200 and resp.content:
                    path = self.settings.thumbs_dir / f"{reel_id}.jpg"
                    path.write_bytes(resp.content)
                    reel = self.repo.get_reel(reel_id)
                    if reel:
                        self.repo.upsert_reel(
                            {
                                "id": reel_id,
                                "url": reel["url"],
                                "thumbnail_url": f"/media/thumbs/{reel_id}.jpg",
                            }
                        )
        except Exception:
            pass

    async def reindex_all_embeddings(self) -> dict[str, Any]:
        """Recompute vector embeddings for every reel using the active embedding provider."""
        reels = self.repo.list_reels(limit=2000)
        updated = 0
        for r in reels:
            doc_text = build_document_text(r)
            if not doc_text.strip():
                continue
            vec, model_name = await asyncio.to_thread(self.embedder.embed_document, doc_text)
            self.repo.upsert_reel(
                {
                    "id": r["id"],
                    "url": r["url"],
                    "embedding": pack_vector(vec),
                    "embedding_model": model_name,
                }
            )
            updated += 1
        return {"reindexed": updated, "embedding_model": self.embedder.active_model_name}
