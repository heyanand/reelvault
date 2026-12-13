"""Pydantic schemas for ReelVault API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ThinkingLevelLiteral = Literal["low", "medium", "high", "xhigh"]


class KeyMoment(BaseModel):
    timestamp: str
    description: str


class ReelBase(BaseModel):
    id: str
    url: str
    source_type: str = "url"
    author_handle: str = ""
    author_name: str = ""
    caption: str = ""
    collection: str = "Saved"
    saved_at: str = ""
    duration_sec: float | None = None
    thumbnail_url: str = ""
    status: str = "pending"
    error_message: str = ""
    title: str = ""
    summary: str = ""
    tags: list[str] = Field(default_factory=list)
    embedding_model: str = ""
    created_at: str = ""
    updated_at: str = ""


class ReelDetailOut(ReelBase):
    transcript: str = ""
    on_screen_text: str = ""
    visual_description: str = ""
    notes: str = ""
    key_moments: list[KeyMoment] = Field(default_factory=list)


class SearchHit(ReelBase):
    score: float = 0.0
    match_reasons: list[str] = Field(default_factory=list)
    snippet_html: str = ""
    snippet_source: str = ""
    transcript_preview: str = ""


class CollectionCount(BaseModel):
    name: str
    count: int


class SearchResponse(BaseModel):
    query: str
    mode: Literal["hybrid", "semantic", "keyword"]
    scope: Literal["all", "video", "caption"]
    total: int
    took_ms: float
    search_engine: str
    items: list[SearchHit]


class ImportUrlRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1)
    collection: str = "Saved"
    notes: str = ""
    caption: str = ""
    analyze_now: bool = True
    thinking_level: ThinkingLevelLiteral | None = None


class ShortcutImportRequest(BaseModel):
    url: str = Field(..., min_length=5)
    collection: str = "Saved"
    notes: str = ""
    analyze_now: bool = True
    thinking_level: ThinkingLevelLiteral | None = None


class AnalyzeReelRequest(BaseModel):
    thinking_level: ThinkingLevelLiteral | None = None


class RuntimeSettingsUpdate(BaseModel):
    thinking_level: ThinkingLevelLiteral


class RuntimeSettingsOut(BaseModel):
    gemini_model: str
    thinking_level: ThinkingLevelLiteral
    supported_thinking_levels: list[ThinkingLevelLiteral]


class ExtensionReelItem(BaseModel):
    url: str
    shortcode: str = ""
    author_handle: str = ""
    author_name: str = ""
    caption: str = ""
    collection: str = "Saved"
    thumbnail_url: str = ""
    saved_at: str = ""


class ExtensionSyncRequest(BaseModel):
    reels: list[ExtensionReelItem] = Field(..., min_length=1)
    analyze_now: bool = True


class ImportResult(BaseModel):
    added: int
    updated: int
    skipped: int
    queued: int
    reel_ids: list[str] = Field(default_factory=list)
    message: str = ""


class ReelUpdateRequest(BaseModel):
    title: str | None = None
    collection: str | None = None
    caption: str | None = None
    notes: str | None = None
    tags: list[str] | None = None


class SystemStatusOut(BaseModel):
    gemini_configured: bool
    gemini_model: str
    gemini_thinking_level: ThinkingLevelLiteral
    supported_thinking_levels: list[ThinkingLevelLiteral]
    gemini_embed_model: str
    cookies_configured: bool
    auth_required: bool
    total_reels: int
    indexed_reels: int
    pending_reels: int
    processing_reels: int
    error_reels: int
    demo_reels: int
    collections: list[CollectionCount]
