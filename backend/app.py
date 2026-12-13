"""FastAPI application entrypoint for ReelVault."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Literal
from urllib.parse import quote

from fastapi import Body, Depends, FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings, VALID_THINKING_LEVELS, get_settings
from .db import ReelRepository
from .embeddings import EmbeddingService, build_document_text, pack_vector
from .importers import URL_EXTRACT_RE, normalize_instagram_url, parse_export_upload
from .models import (
    AnalyzeReelRequest,
    ExtensionSyncRequest,
    ImportResult,
    ImportUrlRequest,
    ReelDetailOut,
    ReelUpdateRequest,
    RuntimeSettingsOut,
    RuntimeSettingsUpdate,
    SearchResponse,
    ShortcutImportRequest,
    SystemStatusOut,
)
from .processor import ReelProcessor
from .search import HybridSearchEngine
from .seed_data import seed_demo_reels

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("reelvault")


def _extract_shared_instagram_url(*candidates: str) -> str:
    """Extract the first Instagram URL from Android/iOS shared text, URL, or title."""
    combined = " ".join(c for c in candidates if c).strip()
    if not combined:
        return ""
    for match in URL_EXTRACT_RE.findall(combined):
        norm = normalize_instagram_url(match)
        if norm:
            return norm[1]
    norm_direct = normalize_instagram_url(combined)
    return norm_direct[1] if norm_direct else combined


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    settings = custom_settings or get_settings()
    settings.ensure_dirs()

    repo = ReelRepository(settings.db_path)
    embedder = EmbeddingService(settings)
    search_engine = HybridSearchEngine(repo, embedder)
    processor = ReelProcessor(repo, embedder, settings)

    if settings.auto_seed_demo and repo.count_reels() == 0:
        seeded = seed_demo_reels(repo, embedder)
        logger.info("Seeded %d curated demo reels into %s", seeded, settings.db_path)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        processor.start()
        yield
        await processor.stop()

    app = FastAPI(
        title="ReelVault",
        description="Self-hosted hybrid semantic + keyword search for saved Instagram Reels",
        version="1.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def verify_token(
        x_vault_token: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
        token: str | None = Query(default=None),
    ) -> None:
        if not settings.vault_access_token:
            return
        bearer = ""
        if authorization and authorization.lower().startswith("bearer "):
            bearer = authorization[7:].strip()
        provided = (x_vault_token or bearer or token or "").strip()
        if provided != settings.vault_access_token:
            raise HTTPException(status_code=401, detail="Invalid or missing vault access token")

    app.state.settings = settings
    app.state.repo = repo
    app.state.embedder = embedder
    app.state.search_engine = search_engine
    app.state.processor = processor

    @app.get("/api/health")
    async def health():
        return {
            "ok": True,
            "gemini_configured": settings.has_gemini,
            "gemini_model": settings.gemini_model,
            "gemini_thinking_level": processor.get_thinking_level(),
        }

    @app.get("/api/status", response_model=SystemStatusOut, dependencies=[Depends(verify_token)])
    async def get_status():
        counts = repo.get_status_counts()
        return SystemStatusOut(
            gemini_configured=settings.has_gemini,
            gemini_model=settings.gemini_model,
            gemini_thinking_level=processor.get_thinking_level(),
            supported_thinking_levels=list(VALID_THINKING_LEVELS),
            gemini_embed_model=embedder.active_model_name,
            cookies_configured=settings.resolved_cookies_path is not None,
            auth_required=bool(settings.vault_access_token),
            total_reels=counts["total"],
            indexed_reels=counts["indexed"],
            pending_reels=counts["pending"],
            processing_reels=counts["processing"],
            error_reels=counts["error"],
            demo_reels=counts["demo"],
            collections=repo.get_collections(),
        )

    @app.get("/api/settings", response_model=RuntimeSettingsOut, dependencies=[Depends(verify_token)])
    async def get_runtime_settings():
        return RuntimeSettingsOut(
            gemini_model=settings.gemini_model,
            thinking_level=processor.get_thinking_level(),
            supported_thinking_levels=list(VALID_THINKING_LEVELS),
        )

    @app.patch("/api/settings", response_model=RuntimeSettingsOut, dependencies=[Depends(verify_token)])
    async def update_runtime_settings(payload: RuntimeSettingsUpdate):
        updated_level = processor.set_thinking_level(payload.thinking_level)
        return RuntimeSettingsOut(
            gemini_model=settings.gemini_model,
            thinking_level=updated_level,
            supported_thinking_levels=list(VALID_THINKING_LEVELS),
        )

    @app.get("/api/search", response_model=SearchResponse, dependencies=[Depends(verify_token)])
    async def search_reels(
        q: str = Query(default="", max_length=400),
        mode: Literal["hybrid", "semantic", "keyword"] = Query(default="hybrid"),
        scope: Literal["all", "video", "caption"] = Query(default="all"),
        collection: str | None = Query(default=None),
        status: str | None = Query(default=None),
        sort: Literal["relevance", "saved_desc", "saved_asc"] = Query(default="relevance"),
        limit: int = Query(default=60, ge=1, le=200),
    ):
        return search_engine.search(
            query=q,
            mode=mode,
            scope=scope,
            collection=collection,
            status=status,
            sort=sort,
            limit=limit,
        )

    @app.get("/api/reels/{reel_id}", response_model=ReelDetailOut, dependencies=[Depends(verify_token)])
    async def get_reel_detail(reel_id: str):
        reel = repo.get_reel(reel_id)
        if not reel:
            raise HTTPException(status_code=404, detail="Reel not found")
        return ReelDetailOut(**reel)

    @app.patch("/api/reels/{reel_id}", response_model=ReelDetailOut, dependencies=[Depends(verify_token)])
    async def update_reel(reel_id: str, payload: ReelUpdateRequest):
        existing = repo.get_reel(reel_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Reel not found")
        updates = payload.model_dump(exclude_none=True)
        updated = repo.update_fields(reel_id, updates)
        assert updated is not None
        doc_text = build_document_text(updated)
        if doc_text.strip():
            vec, model_name = embedder.embed_document(doc_text)
            updated = repo.update_fields(
                reel_id,
                {"embedding": pack_vector(vec), "embedding_model": model_name},
            )
            assert updated is not None
        return ReelDetailOut(**updated)

    @app.delete("/api/reels/{reel_id}", dependencies=[Depends(verify_token)])
    async def delete_reel(reel_id: str):
        deleted = repo.delete_reel(reel_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Reel not found")
        return {"deleted": True, "id": reel_id}

    @app.post("/api/reels/{reel_id}/analyze", dependencies=[Depends(verify_token)])
    async def analyze_reel(
        reel_id: str,
        payload: AnalyzeReelRequest | None = Body(default=None),
    ):
        reel = repo.get_reel(reel_id)
        if not reel:
            raise HTTPException(status_code=404, detail="Reel not found")
        if reel.get("source_type") == "demo":
            return {"queued": False, "message": "Demo reels are already pre-analyzed."}
        level = payload.thinking_level if payload and payload.thinking_level else processor.get_thinking_level()
        repo.upsert_reel({"id": reel_id, "url": reel["url"], "status": "pending", "error_message": ""})
        processor.enqueue(reel_id, thinking_level=level)
        return {
            "queued": True,
            "id": reel_id,
            "thinking_level": level,
            "message": f"Queued for {settings.gemini_model} analysis (thinking: {level}).",
        }

    @app.post("/api/import/urls", response_model=ImportResult, dependencies=[Depends(verify_token)])
    async def import_urls(payload: ImportUrlRequest):
        added = 0
        updated = 0
        skipped = 0
        queued = 0
        reel_ids: list[str] = []

        for raw in payload.urls:
            norm = normalize_instagram_url(raw)
            if not norm:
                skipped += 1
                continue
            code, canon_url = norm
            record = {
                "id": code,
                "url": canon_url,
                "collection": payload.collection.strip() or "Saved",
                "force_collection": bool(payload.collection.strip() and payload.collection.strip() != "Saved"),
                "caption": payload.caption.strip(),
                "notes": payload.notes.strip(),
                "source_type": "url",
                "status": "pending",
            }
            rid, created = repo.upsert_reel(record)
            reel_ids.append(rid)
            if created:
                added += 1
            else:
                updated += 1

            if record["caption"] or record["notes"]:
                current = repo.get_reel(rid)
                if current:
                    vec, model_name = embedder.embed_document(build_document_text(current))
                    repo.upsert_reel(
                        {
                            "id": rid,
                            "url": canon_url,
                            "embedding": pack_vector(vec),
                            "embedding_model": model_name,
                        }
                    )

            if payload.analyze_now:
                if processor.enqueue(rid, thinking_level=payload.thinking_level):
                    queued += 1

        return ImportResult(
            added=added,
            updated=updated,
            skipped=skipped,
            queued=queued,
            reel_ids=reel_ids,
            message=f"Added {added}, updated {updated}, queued {queued} for video indexing.",
        )

    @app.post("/api/import/shortcut", response_model=ImportResult, dependencies=[Depends(verify_token)])
    async def import_from_mobile_shortcut(payload: ShortcutImportRequest):
        """One-step endpoint designed for iOS Apple Shortcuts and Android mobile share automation."""
        extracted = _extract_shared_instagram_url(payload.url)
        norm = normalize_instagram_url(extracted)
        if not norm:
            raise HTTPException(
                status_code=400,
                detail="No valid Instagram Reel or Post URL found in shared text.",
            )
        code, canon_url = norm
        record = {
            "id": code,
            "url": canon_url,
            "collection": payload.collection.strip() or "Saved",
            "force_collection": bool(payload.collection.strip() and payload.collection.strip() != "Saved"),
            "notes": payload.notes.strip(),
            "source_type": "url",
            "status": "pending",
        }
        rid, created = repo.upsert_reel(record)
        queued = 0
        if payload.analyze_now and processor.enqueue(rid, thinking_level=payload.thinking_level):
            queued = 1
        return ImportResult(
            added=1 if created else 0,
            updated=0 if created else 1,
            skipped=0,
            queued=queued,
            reel_ids=[rid],
            message=f"Saved reel {rid} to '{record['collection']}' and queued for AI indexing.",
        )

    @app.post("/api/import/export", response_model=ImportResult, dependencies=[Depends(verify_token)])
    async def import_instagram_export(
        file: UploadFile = File(...),
        analyze_now: bool = Form(default=True),
        default_collection: str = Form(default="Saved"),
    ):
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Uploaded file is empty")
        try:
            parsed_items = parse_export_upload(file.filename or "export.json", raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not parse Instagram export: {exc}")

        if not parsed_items:
            raise HTTPException(
                status_code=400,
                detail="No Instagram reel/post URLs found. Upload saved_posts.json, saved_collections.json, or the Instagram ZIP export.",
            )

        added = 0
        updated = 0
        queued = 0
        reel_ids: list[str] = []

        for item in parsed_items:
            if item.get("collection") in ("", "Saved") and default_collection.strip():
                item["collection"] = default_collection.strip()
            rid, created = repo.upsert_reel(item)
            reel_ids.append(rid)
            if created:
                added += 1
            else:
                updated += 1
            if analyze_now:
                existing = repo.get_reel(rid)
                if existing and existing.get("status") != "indexed":
                    if processor.enqueue(rid):
                        queued += 1

        return ImportResult(
            added=added,
            updated=updated,
            skipped=0,
            queued=queued,
            reel_ids=reel_ids,
            message=f"Imported {len(parsed_items)} saved items ({added} new, {updated} merged, {queued} queued for AI indexing).",
        )

    @app.post("/api/import/extension", response_model=ImportResult, dependencies=[Depends(verify_token)])
    async def import_from_extension(payload: ExtensionSyncRequest):
        added = 0
        updated = 0
        skipped = 0
        queued = 0
        reel_ids: list[str] = []

        for item in payload.reels:
            norm = normalize_instagram_url(item.url)
            if not norm:
                skipped += 1
                continue
            code, canon_url = norm
            record = {
                "id": item.shortcode.strip() or code,
                "url": canon_url,
                "author_handle": item.author_handle.strip(),
                "author_name": item.author_name.strip(),
                "caption": item.caption.strip(),
                "collection": item.collection.strip() or "Saved",
                "force_collection": bool(item.collection.strip() and item.collection.strip() != "Saved"),
                "thumbnail_url": item.thumbnail_url.strip(),
                "saved_at": item.saved_at.strip(),
                "source_type": "extension",
            }
            existing = repo.get_reel(record["id"])
            if not existing:
                record["status"] = "pending"
            rid, created = repo.upsert_reel(record)
            reel_ids.append(rid)
            if created:
                added += 1
            else:
                updated += 1

            current = repo.get_reel(rid)
            if current and (current.get("caption") or current.get("author_handle")):
                vec, model_name = embedder.embed_document(build_document_text(current))
                repo.upsert_reel(
                    {
                        "id": rid,
                        "url": canon_url,
                        "embedding": pack_vector(vec),
                        "embedding_model": model_name,
                    }
                )

            if payload.analyze_now and (not existing or existing.get("status") != "indexed"):
                if processor.enqueue(rid):
                    queued += 1

        return ImportResult(
            added=added,
            updated=updated,
            skipped=skipped,
            queued=queued,
            reel_ids=reel_ids,
            message=f"Synced {added + updated} reels from Instagram Web ({added} new, {queued} queued for AI indexing).",
        )

    @app.post("/api/admin/reindex", dependencies=[Depends(verify_token)])
    async def reindex_embeddings():
        return await processor.reindex_all_embeddings()

    @app.post("/api/admin/analyze-pending", dependencies=[Depends(verify_token)])
    async def analyze_pending():
        pending = repo.list_reels(status="pending", limit=200)
        errored = repo.list_reels(status="error", limit=200)
        queued = 0
        for r in pending + errored:
            if r.get("source_type") == "demo":
                continue
            repo.upsert_reel({"id": r["id"], "url": r["url"], "status": "pending", "error_message": ""})
            if processor.enqueue(r["id"]):
                queued += 1
        return {"queued": queued, "thinking_level": processor.get_thinking_level()}

    @app.post("/api/admin/seed-demo", dependencies=[Depends(verify_token)])
    async def trigger_seed_demo():
        added = seed_demo_reels(repo, embedder)
        return {"added": added, "total_reels": repo.count_reels()}

    @app.delete("/api/admin/demo", dependencies=[Depends(verify_token)])
    async def clear_demo_reels():
        removed = repo.delete_demo_reels()
        return {"removed": removed, "total_reels": repo.count_reels()}

    # Cross-platform mobile share target (Android Chrome PWA Share Target & iOS Shortcuts Open URL)
    @app.get("/share")
    async def pwa_share_target(
        url: str = Query(default=""),
        text: str = Query(default=""),
        title: str = Query(default=""),
    ):
        shared = _extract_shared_instagram_url(url, text, title)
        return RedirectResponse(url=f"/?share={quote(shared, safe='')}")

    app.mount("/media", StaticFiles(directory=str(settings.data_dir)), name="media")

    if settings.frontend_dir.exists():
        assets_dir = settings.frontend_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/")
        async def serve_index():
            return FileResponse(settings.frontend_dir / "index.html")

        @app.get("/styles.css")
        async def serve_css():
            return FileResponse(settings.frontend_dir / "styles.css", media_type="text/css")

        @app.get("/app.js")
        async def serve_js():
            return FileResponse(settings.frontend_dir / "app.js", media_type="application/javascript")

        @app.get("/manifest.webmanifest")
        async def serve_manifest():
            return FileResponse(
                settings.frontend_dir / "manifest.webmanifest",
                media_type="application/manifest+json",
            )

        @app.get("/sw.js")
        async def serve_sw():
            return FileResponse(settings.frontend_dir / "sw.js", media_type="application/javascript")

    return app


app = create_app()
