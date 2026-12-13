"""Embedding providers: Gemini semantic embeddings + local concept-vector fallback."""

from __future__ import annotations

import hashlib
import logging
import math
import re
from typing import Iterable

import numpy as np

from .config import Settings

logger = logging.getLogger(__name__)

TOKEN_RE = re.compile(r"[a-z0-9']+")

# Curated semantic concept groups so local fallback handles conceptual/synonym
# queries out-of-the-box before a GEMINI_API_KEY is configured.
CONCEPT_GROUPS: list[tuple[str, set[str]]] = [
    (
        "cooking_dinner_recipe",
        {
            "recipe", "dinner", "lunch", "meal", "cook", "cooking", "kitchen",
            "easy", "quick", "weeknight", "fast", "minute", "minutes", "10-min",
            "20-min", "pan", "sheet", "roast", "bake", "saute", "boil", "dish",
            "food", "eat", "hungry", "delicious", "savory", "comfort", "homemade",
        },
    ),
    (
        "spicy_noodles_asian",
        {
            "noodle", "noodles", "ramen", "pasta", "chili", "chilli", "spicy",
            "garlic", "scallion", "scallions", "gochugaru", "sesame", "soy",
            "sauce", "oil", "sizzle", "asian", "korean", "chinese", "umami",
            "crispy", "chopsticks", "bowl", "broth",
        },
    ),
    (
        "italian_baked_pasta",
        {
            "gnocchi", "pasta", "tomato", "tomatoes", "burrata", "mozzarella",
            "cheese", "basil", "olive", "broccolini", "broccoli", "oven",
            "sheetpan", "sheet", "tray", "roast", "roasted", "blistered",
            "vegetarian", "italian", "crispy", "golden",
        },
    ),
    (
        "coffee_tea_drinks",
        {
            "matcha", "latte", "iced", "coffee", "cafe", "espresso", "pourover",
            "whisk", "chasen", "oat", "milk", "foam", "ceremonial", "drink",
            "beverage", "morning", "caffeine", "syrup", "vanilla", "barista",
            "sweet", "tiramisu", "pastry", "bakery", "tea",
        },
    ),
    (
        "home_decor_lighting",
        {
            "home", "apartment", "rental", "renter", "room", "bedroom", "living",
            "cozy", "warm", "lamp", "lamps", "lighting", "light", "lights",
            "bulb", "2700k", "fluorescent", "overhead", "glow", "ambient",
            "lantern", "paper", "noguchi", "linen", "pleated", "puck",
            "rechargeable", "drill", "nodrill", "decor", "interior", "aesthetic",
            "vibe", "coziness", "shelf", "cabinet",
        },
    ),
    (
        "mobility_stretch_workout",
        {
            "stretch", "stretches", "stretching", "mobility", "workout", "exercise",
            "routine", "desk", "office", "posture", "neck", "stiff", "shoulder",
            "shoulders", "back", "spine", "thoracic", "chest", "tension", "tight",
            "pain", "relief", "ache", "ergonomic", "yoga", "mat", "chin", "tuck",
            "doorway", "trap", "traps", "upper", "break", "body", "fitness",
        },
    ),
    (
        "travel_japan_kyoto",
        {
            "travel", "trip", "itinerary", "vacation", "guide", "japan", "kyoto",
            "tokyo", "osaka", "cafe", "hidden", "gem", "walk", "walking", "street",
            "alley", "courtyard", "machiya", "temple", "shrine", "philosopher",
            "cherry", "blossom", "spring", "morning", "weekenders", "sightseeing",
            "city", "explore", "destination",
        },
    ),
    (
        "packing_luggage_style",
        {
            "pack", "packing", "suitcase", "luggage", "carryon", "carry", "bag",
            "flight", "airport", "airline", "checked", "cube", "cubes",
            "compression", "capsule", "wardrobe", "outfit", "outfits", "clothes",
            "clothing", "linen", "trousers", "sweater", "merino", "shoes",
            "loafers", "fold", "rolling", "light", "minimalist", "style", "fashion",
            "10-day", "week", "trip", "travel",
        },
    ),
    (
        "skincare_beauty_barrier",
        {
            "skin", "skincare", "beauty", "face", "routine", "night", "winter",
            "dry", "flaky", "peeling", "irritated", "redness", "sensitive",
            "barrier", "repair", "heal", "hydration", "hydrating", "moisture",
            "moisturizer", "cream", "serum", "ceramide", "ceramides", "panthenol",
            "retinol", "tretinoin", "slugging", "ointment", "glass", "glow",
            "dewy", "soothing", "dermatologist",
        },
    ),
]


def pack_vector(vec: np.ndarray) -> bytes:
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    if norm > 0:
        arr = arr / norm
    return arr.tobytes()


def unpack_vector(blob: bytes | None) -> np.ndarray | None:
    if not blob:
        return None
    return np.frombuffer(blob, dtype=np.float32)


def build_document_text(reel: dict, *, scope: str = "all") -> str:
    """Build unified text representation for embedding a reel."""
    tags = " ".join(reel.get("tags") or [])
    moments = " ".join(
        m.get("description", "") for m in (reel.get("key_moments") or []) if isinstance(m, dict)
    )
    if scope == "video":
        parts = [
            reel.get("title", ""),
            reel.get("summary", ""),
            reel.get("transcript", ""),
            reel.get("on_screen_text", ""),
            reel.get("visual_description", ""),
            moments,
            tags,
        ]
    elif scope == "caption":
        parts = [
            reel.get("caption", ""),
            reel.get("author_handle", ""),
            reel.get("author_name", ""),
            reel.get("collection", ""),
            reel.get("notes", ""),
        ]
    else:
        parts = [
            f"Title: {reel.get('title', '')}",
            f"Collection: {reel.get('collection', '')}",
            f"Creator: {reel.get('author_handle', '')} {reel.get('author_name', '')}",
            f"Caption: {reel.get('caption', '')}",
            f"Summary: {reel.get('summary', '')}",
            f"Spoken Transcript: {reel.get('transcript', '')}",
            f"On-Screen Text: {reel.get('on_screen_text', '')}",
            f"Visuals: {reel.get('visual_description', '')}",
            f"Key Moments: {moments}",
            f"Tags: {tags}",
            f"Notes: {reel.get('notes', '')}",
        ]
    return "\n".join(p.strip() for p in parts if p and p.strip())


def _tokenize(text: str) -> list[str]:
    raw_tokens = TOKEN_RE.findall(text.lower())
    out: list[str] = []
    for tok in raw_tokens:
        tok = tok.strip("'")
        if len(tok) < 2:
            continue
        out.append(tok)
        # Lightweight singularization/stemming for matching plurals & verb forms
        if len(tok) > 4 and tok.endswith("ies"):
            out.append(tok[:-3] + "y")
        elif len(tok) > 4 and tok.endswith("ing"):
            out.append(tok[:-3])
        elif len(tok) > 3 and tok.endswith("es"):
            out.append(tok[:-2])
        elif len(tok) > 3 and tok.endswith("s"):
            out.append(tok[:-1])
    return out


class LocalSemanticEmbedder:
    """Fast, deterministic, zero-API semantic vector engine for local & demo mode."""

    MODEL_NAME = "local-concept-v1"
    HASH_DIM = 256

    def __init__(self) -> None:
        self.concept_dim = len(CONCEPT_GROUPS)
        self.dim = self.concept_dim + self.HASH_DIM

    @staticmethod
    def _hash_slot(feature: str, dim: int) -> tuple[int, float]:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest[:4], "little")
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        return val % dim, sign

    def embed_text(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        tokens = _tokenize(text)
        if not tokens:
            return vec

        token_set = set(tokens)
        # 1. Concept dimensions (strong semantic bridge for paraphrases)
        for idx, (_, vocab) in enumerate(CONCEPT_GROUPS):
            overlap = token_set.intersection(vocab)
            if overlap:
                # Smooth log-tf weighting so matching multiple concept terms stands out
                vec[idx] = 1.8 * math.log1p(len(overlap))

        # 2. Hashed word unigrams + bigrams + character 4-grams
        offset = self.concept_dim
        counts: dict[str, float] = {}
        for tok in tokens:
            counts[f"w:{tok}"] = counts.get(f"w:{tok}", 0.0) + 1.0
            if len(tok) >= 4:
                for i in range(len(tok) - 3):
                    cg = f"c:{tok[i:i + 4]}"
                    counts[cg] = counts.get(cg, 0.0) + 0.35

        for a, b in zip(tokens, tokens[1:]):
            if a != b:
                bg = f"b:{a}_{b}"
                counts[bg] = counts.get(bg, 0.0) + 1.2

        for feat, weight in counts.items():
            slot, sign = self._hash_slot(feat, self.HASH_DIM)
            vec[offset + slot] += sign * math.log1p(weight)

        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec


class EmbeddingService:
    """Unified embedding facade using Gemini API when configured, else LocalSemanticEmbedder."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.local = LocalSemanticEmbedder()
        self._client = None

    def _get_gemini_client(self):
        if not self.settings.has_gemini:
            return None
        if self._client is None:
            from google import genai

            self._client = genai.Client(api_key=self.settings.gemini_api_key)
        return self._client

    @property
    def active_model_name(self) -> str:
        if self.settings.has_gemini:
            return self.settings.gemini_embed_model
        return self.local.MODEL_NAME

    def embed_document(self, text: str) -> tuple[np.ndarray, str]:
        """Embed a reel document. Falls back gracefully if Gemini call fails."""
        if self.settings.has_gemini:
            try:
                vec = self._embed_with_gemini(text, task_type="RETRIEVAL_DOCUMENT")
                return vec, self.settings.gemini_embed_model
            except Exception as exc:
                logger.warning("Gemini document embedding failed, falling back to local: %s", exc)
        return self.local.embed_text(text), self.local.MODEL_NAME

    def embed_query(self, query: str, *, prefer_model: str | None = None) -> tuple[np.ndarray, str]:
        """Embed a search query matching the target vector space."""
        use_gemini = self.settings.has_gemini and (
            prefer_model is None or prefer_model != self.local.MODEL_NAME
        )
        if use_gemini:
            try:
                vec = self._embed_with_gemini(query, task_type="RETRIEVAL_QUERY")
                return vec, self.settings.gemini_embed_model
            except Exception as exc:
                logger.warning("Gemini query embedding failed, falling back to local: %s", exc)
        return self.local.embed_text(query), self.local.MODEL_NAME

    def _embed_with_gemini(self, text: str, *, task_type: str) -> np.ndarray:
        from google.genai import types

        client = self._get_gemini_client()
        response = client.models.embed_content(
            model=self.settings.gemini_embed_model,
            contents=text[:12000],
            config=types.EmbedContentConfig(
                task_type=task_type,
                output_dimensionality=self.settings.embed_dimensions,
            ),
        )
        values = response.embeddings[0].values
        arr = np.asarray(values, dtype=np.float32)
        norm = float(np.linalg.norm(arr))
        if norm > 0:
            arr /= norm
        return arr


def batch_cosine_similarity(query_vec: np.ndarray, doc_vecs: Iterable[np.ndarray]) -> list[float]:
    vecs = list(doc_vecs)
    if not vecs:
        return []
    mat = np.vstack(vecs)
    scores = mat @ query_vec
    return [float(s) for s in scores]
