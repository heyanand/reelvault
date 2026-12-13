"""Hybrid keyword (FTS5 BM25) + semantic (vector cosine) search with RRF fusion."""

from __future__ import annotations

import html
import re
import time
from typing import Any, Literal

import numpy as np

from .db import ReelRepository
from .embeddings import EmbeddingService, LocalSemanticEmbedder, build_document_text, unpack_vector

SearchMode = Literal["hybrid", "semantic", "keyword"]
SearchScope = Literal["all", "video", "caption"]

QUERY_WORD_RE = re.compile(r'"([^"]+)"|([A-Za-z0-9_]+)')

FIELD_LABELS = {
    "title": "Title",
    "caption": "Caption",
    "summary": "Video Summary",
    "transcript": "Spoken Audio",
    "on_screen_text": "On-Screen Text",
    "visual_description": "Visuals",
    "tags": "Tags",
    "notes": "Personal Notes",
    "author_handle": "Creator",
    "author_name": "Creator",
    "collection": "Collection",
}

VIDEO_FIELDS = ("transcript", "on_screen_text", "visual_description", "summary", "title", "tags")
CAPTION_FIELDS = ("caption", "author_handle", "author_name", "collection", "notes")
ALL_FIELDS = (
    "transcript",
    "on_screen_text",
    "visual_description",
    "caption",
    "summary",
    "title",
    "tags",
    "notes",
    "author_handle",
    "collection",
)


STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "how",
    "in", "is", "it", "of", "on", "or", "that", "the", "this", "to", "with",
}


def _extract_terms(query: str) -> list[str]:
    terms: list[str] = []
    for quoted, bare in QUERY_WORD_RE.findall(query):
        val = (quoted or bare).strip()
        if len(val) >= 2 and (quoted or val.lower() not in STOP_WORDS):
            terms.append(val)
    return terms


def _build_fts_query(query: str, *, use_or: bool = False) -> str:
    """Safely convert user text into an FTS5 MATCH expression."""
    parts: list[str] = []
    for quoted, bare in QUERY_WORD_RE.findall(query):
        if quoted:
            clean = quoted.replace('"', "").strip()
            if clean:
                parts.append(f'"{clean}"')
        elif bare:
            clean = bare.strip()
            if clean and clean.lower() not in STOP_WORDS:
                parts.append(f"{clean}*" if len(clean) >= 3 else clean)
    if not parts:
        # Fallback if the user searched only stop words
        for _, bare in QUERY_WORD_RE.findall(query):
            if bare.strip():
                parts.append(bare.strip())
    if not parts:
        return ""
    joiner = " OR " if use_or else " AND "
    return joiner.join(parts)


def _scope_columns(scope: SearchScope) -> list[str]:
    if scope == "video":
        return ["title", "summary", "transcript", "on_screen_text", "visual_description", "tags"]
    if scope == "caption":
        return ["caption", "author_handle", "author_name", "collection", "notes"]
    return [
        "title",
        "caption",
        "summary",
        "transcript",
        "on_screen_text",
        "visual_description",
        "tags",
        "notes",
        "author_handle",
        "author_name",
        "collection",
    ]


def _highlight_excerpt(text: str, terms: list[str], max_len: int = 165) -> tuple[str, int]:
    """Return an HTML-safe excerpt with word-boundary <mark> highlights and term hit count."""
    if not text:
        return "", 0
    best_pos = -1
    hits = 0
    matched_terms: list[str] = []
    for term in terms:
        candidates = [term]
        if len(term) > 4 and term.lower().endswith("s"):
            candidates.append(term[:-1])
        for cand in candidates:
            m = re.search(rf"\b{re.escape(cand)}", text, flags=re.IGNORECASE)
            if m:
                hits += 1
                matched_terms.append(cand)
                if best_pos == -1 or m.start() < best_pos:
                    best_pos = m.start()
                break

    if hits == 0:
        snippet = text[:max_len].strip()
        if len(text) > max_len:
            snippet += "…"
        return html.escape(snippet), 0

    start = max(0, best_pos - 48)
    end = min(len(text), start + max_len)
    if start > 0:
        space = text.find(" ", start)
        if space != -1 and space < best_pos:
            start = space + 1
    excerpt = text[start:end].strip()
    if start > 0:
        excerpt = "…" + excerpt
    if end < len(text):
        excerpt = excerpt + "…"

    escaped = html.escape(excerpt)
    unique_terms = sorted(set(matched_terms), key=len, reverse=True)
    pattern = re.compile(
        r"\b(" + "|".join(re.escape(html.escape(t)) for t in unique_terms) + r"\w*)",
        flags=re.IGNORECASE,
    )
    highlighted = pattern.sub(r"<mark>\1</mark>", escaped)
    return highlighted, hits


def _analyze_field_matches(
    reel: dict[str, Any],
    terms: list[str],
    scope: SearchScope,
    has_semantic: bool,
) -> tuple[list[str], str, str]:
    """Determine why a reel matched and extract the best highlighted snippet."""
    if scope == "video":
        fields = VIDEO_FIELDS
    elif scope == "caption":
        fields = CAPTION_FIELDS
    else:
        fields = ALL_FIELDS

    reasons: list[str] = []
    best_snippet = ""
    best_source = ""
    best_hits = 0

    for field in fields:
        val = reel.get(field)
        if isinstance(val, list):
            text = ", ".join(str(x) for x in val)
        else:
            text = str(val or "")
        if not text:
            continue
        snippet_html, hits = _highlight_excerpt(text, terms)
        if hits > 0:
            label = FIELD_LABELS.get(field, field)
            if label not in reasons:
                reasons.append(label)
            if hits > best_hits:
                best_hits = hits
                best_snippet = snippet_html
                best_source = label

    if has_semantic and (not reasons or "Semantic Match" not in reasons):
        if len(reasons) < 3:
            reasons.append("Semantic Match")

    if not best_snippet:
        fallback_field = "caption" if scope == "caption" else "summary"
        fallback_text = (
            reel.get(fallback_field)
            or reel.get("summary")
            or reel.get("caption")
            or reel.get("transcript")
            or ""
        )
        best_snippet, _ = _highlight_excerpt(str(fallback_text), terms)
        best_source = FIELD_LABELS.get(fallback_field, "Summary")

    return reasons[:3], best_snippet, best_source


class HybridSearchEngine:
    """Combines SQLite FTS5 BM25 keyword search and dense vector cosine search."""

    def __init__(self, repo: ReelRepository, embedder: EmbeddingService):
        self.repo = repo
        self.embedder = embedder

    def search(
        self,
        *,
        query: str = "",
        mode: SearchMode = "hybrid",
        scope: SearchScope = "all",
        collection: str | None = None,
        status: str | None = None,
        sort: str = "relevance",
        limit: int = 50,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        q = (query or "").strip()

        candidates = self.repo.list_reels(
            collection=collection,
            status=status,
            sort="saved_asc" if sort == "saved_asc" else "saved_desc",
            limit=500,
        )
        candidate_map = {r["id"]: r for r in candidates}

        if not q:
            items = [self._to_hit(r, score=100.0, reasons=[], snippet_html="", snippet_source="") for r in candidates[:limit]]
            for item, raw in zip(items, candidates[:limit]):
                preview = raw.get("summary") or raw.get("caption") or ""
                item["snippet_html"] = html.escape(preview[:140] + ("…" if len(preview) > 140 else ""))
                item["snippet_source"] = "Video Summary" if raw.get("summary") else "Caption"
            return {
                "query": "",
                "mode": mode,
                "scope": scope,
                "total": len(items),
                "took_ms": round((time.perf_counter() - t0) * 1000, 2),
                "search_engine": self.embedder.active_model_name,
                "items": items,
            }

        terms = _extract_terms(q)
        kw_ranks: dict[str, int] = {}
        sem_ranks: dict[str, int] = {}
        sem_scores: dict[str, float] = {}
        used_engine = self.embedder.active_model_name

        # 1. Keyword FTS5 BM25 search
        if mode in ("hybrid", "keyword") and candidate_map:
            kw_ids = self._fts_search(q, scope=scope, allowed_ids=set(candidate_map.keys()))
            for rank, rid in enumerate(kw_ids, start=1):
                kw_ranks[rid] = rank

        # 2. Semantic Vector search
        if mode in ("hybrid", "semantic") and candidate_map:
            sem_ranked, used_engine = self._semantic_search(q, candidates, scope=scope)
            for rank, (rid, sim) in enumerate(sem_ranked, start=1):
                sem_ranks[rid] = rank
                sem_scores[rid] = sim

        # 3. Combine scores via Reciprocal Rank Fusion (RRF)
        all_ids = set(kw_ranks.keys()) | set(sem_ranks.keys())
        k = 24.0
        scored: list[tuple[str, float]] = []

        for rid in all_ids:
            rrf = 0.0
            if rid in kw_ranks:
                rrf += 1.15 / (k + kw_ranks[rid])
            if rid in sem_ranks:
                weight = 1.0 if mode == "hybrid" else 1.5
                # Boost strongly when cosine similarity is high
                sim_bonus = max(0.0, sem_scores.get(rid, 0.0)) * 0.02
                rrf += (weight / (k + sem_ranks[rid])) + sim_bonus
            scored.append((rid, rrf))

        if sort == "saved_desc":
            scored.sort(key=lambda x: candidate_map[x[0]].get("saved_at", ""), reverse=True)
        elif sort == "saved_asc":
            scored.sort(key=lambda x: candidate_map[x[0]].get("saved_at", ""))
        else:
            scored.sort(key=lambda x: x[1], reverse=True)

        max_rrf = scored[0][1] if scored else 1.0
        hits: list[dict[str, Any]] = []
        for rid, raw_score in scored[:limit]:
            reel = candidate_map[rid]
            norm_score = round(min(99.0, max(12.0, (raw_score / max_rrf) * 98.0)), 1) if max_rrf > 0 else 50.0
            reasons, snippet_html, snippet_source = _analyze_field_matches(
                reel,
                terms,
                scope,
                has_semantic=rid in sem_ranks,
            )
            hits.append(
                self._to_hit(
                    reel,
                    score=norm_score,
                    reasons=reasons,
                    snippet_html=snippet_html,
                    snippet_source=snippet_source,
                )
            )

        return {
            "query": q,
            "mode": mode,
            "scope": scope,
            "total": len(hits),
            "took_ms": round((time.perf_counter() - t0) * 1000, 2),
            "search_engine": used_engine,
            "items": hits,
        }

    def _fts_search(self, query: str, *, scope: SearchScope, allowed_ids: set[str]) -> list[str]:
        cols = _scope_columns(scope)
        col_filter = "{" + " ".join(cols) + "} : "
        # BM25 weights aligned with reels_fts column order:
        # reel_id(0), title(1), caption(2), summary(3), transcript(4),
        # on_screen_text(5), visual_description(6), tags(7), notes(8),
        # author_handle(9), author_name(10), collection(11)
        weights = "0.0, 4.0, 3.0, 2.5, 3.2, 3.5, 2.6, 3.0, 2.5, 2.0, 1.5, 1.8"

        for use_or in (False, True):
            fts_expr = _build_fts_query(query, use_or=use_or)
            if not fts_expr:
                return []
            scoped_expr = f"{col_filter}({fts_expr})"
            try:
                with self.repo.connect() as conn:
                    rows = conn.execute(
                        f"""
                        SELECT reel_id, bm25(reels_fts, {weights}) AS rank_score
                        FROM reels_fts
                        WHERE reels_fts MATCH ?
                        ORDER BY rank_score ASC
                        LIMIT 150
                        """,
                        (scoped_expr,),
                    ).fetchall()
            except Exception:
                continue

            ids = [r["reel_id"] for r in rows if r["reel_id"] in allowed_ids]
            if ids:
                return ids
        return []

    def _semantic_search(
        self,
        query: str,
        candidates: list[dict[str, Any]],
        *,
        scope: SearchScope,
    ) -> tuple[list[tuple[str, float]], str]:
        if not candidates:
            return [], self.embedder.active_model_name

        # Determine if stored embeddings match Gemini model (when scope == "all")
        gemini_ready = (
            scope == "all"
            and self.embedder.settings.has_gemini
            and any(
                r.get("embedding") and r.get("embedding_model") == self.embedder.settings.gemini_embed_model
                for r in candidates
            )
        )

        if gemini_ready:
            q_vec, used_model = self.embedder.embed_query(
                query, prefer_model=self.embedder.settings.gemini_embed_model
            )
            scored: list[tuple[str, float]] = []
            for r in candidates:
                if r.get("embedding") and r.get("embedding_model") == used_model:
                    d_vec = unpack_vector(r["embedding"])
                    if d_vec is not None and d_vec.shape == q_vec.shape:
                        sim = float(np.dot(d_vec, q_vec))
                        if sim >= 0.36:
                            scored.append((r["id"], sim))
            scored.sort(key=lambda x: x[1], reverse=True)
            return scored, used_model

        # Scoped or local semantic mode: compute fast concept-vector cosine similarity
        local = self.embedder.local
        q_vec = local.embed_text(query)
        scored = []
        for r in candidates:
            if scope == "all" and r.get("embedding") and r.get("embedding_model") == LocalSemanticEmbedder.MODEL_NAME:
                d_vec = unpack_vector(r["embedding"])
            else:
                text = build_document_text(r, scope=scope)
                d_vec = local.embed_text(text)
            if d_vec is not None and d_vec.shape == q_vec.shape:
                sim = float(np.dot(d_vec, q_vec))
                if sim >= 0.14:
                    scored.append((r["id"], sim))

        scored.sort(key=lambda x: x[1], reverse=True)
        # Keep meaningful matches relative to the top score
        if scored:
            top = scored[0][1]
            floor = max(0.14, top * 0.42)
            scored = [(rid, s) for rid, s in scored if s >= floor]
        return scored, LocalSemanticEmbedder.MODEL_NAME

    @staticmethod
    def _to_hit(
        reel: dict[str, Any],
        *,
        score: float,
        reasons: list[str],
        snippet_html: str,
        snippet_source: str,
    ) -> dict[str, Any]:
        transcript = reel.get("transcript", "")
        return {
            "id": reel["id"],
            "url": reel["url"],
            "source_type": reel["source_type"],
            "author_handle": reel["author_handle"],
            "author_name": reel["author_name"],
            "caption": reel["caption"],
            "collection": reel["collection"],
            "saved_at": reel["saved_at"],
            "duration_sec": reel["duration_sec"],
            "thumbnail_url": reel["thumbnail_url"],
            "status": reel["status"],
            "error_message": reel["error_message"],
            "title": reel["title"] or reel["caption"][:60] or f"Reel {reel['id']}",
            "summary": reel["summary"],
            "tags": reel.get("tags", []),
            "embedding_model": reel.get("embedding_model", ""),
            "created_at": reel["created_at"],
            "updated_at": reel["updated_at"],
            "score": score,
            "match_reasons": reasons,
            "snippet_html": snippet_html,
            "snippet_source": snippet_source,
            "transcript_preview": transcript[:140] + ("…" if len(transcript) > 140 else ""),
        }
