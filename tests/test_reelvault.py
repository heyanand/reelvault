"""Automated unit and API integration tests for ReelVault."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import Settings
from backend.importers import normalize_instagram_url, parse_export_upload


@pytest.fixture()
def client(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data",
        gemini_api_key="",
        auto_seed_demo=True,
        vault_access_token="",
    )
    app = create_app(settings)
    with TestClient(app) as tc:
        yield tc


def test_normalize_instagram_urls():
    assert normalize_instagram_url("https://www.instagram.com/reel/C8xYz12AbCd/?igsh=abc") == (
        "C8xYz12AbCd",
        "https://www.instagram.com/reel/C8xYz12AbCd/",
    )
    assert normalize_instagram_url("https://instagram.com/username/reel/D9abcDE1234/") == (
        "D9abcDE1234",
        "https://www.instagram.com/reel/D9abcDE1234/",
    )
    assert normalize_instagram_url("https://www.instagram.com/p/E123456789/") == (
        "E123456789",
        "https://www.instagram.com/p/E123456789/",
    )
    assert normalize_instagram_url("https://example.com/not-ig") is None


def test_parse_instagram_zip_export_merges_collections():
    saved_posts = {
        "saved_saved_media": [
            {
                "title": "chef_maria",
                "string_map_data": {
                    "Saved on": {
                        "href": "https://www.instagram.com/reel/ABC123456/",
                        "timestamp": 1733000000,
                    }
                },
            },
            {
                "title": "home_tips",
                "string_map_data": {
                    "Saved on": {
                        "href": "https://www.instagram.com/reel/XYZ987654/",
                        "timestamp": 1733100000,
                    }
                },
            },
        ]
    }
    saved_collections = {
        "saved_saved_collections": [
            {"title": "Collection", "string_map_data": {"Name": {"value": "Pasta Recipes"}}},
            {
                "title": "",
                "string_map_data": {
                    "Name": {
                        "href": "https://www.instagram.com/reel/ABC123456/",
                        "value": "chef_maria",
                        "timestamp": 1733000100,
                    }
                },
            },
        ]
    }

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("your_instagram_activity/saved/saved_posts.json", json.dumps(saved_posts))
        zf.writestr("your_instagram_activity/saved/saved_collections.json", json.dumps(saved_collections))

    items = parse_export_upload("instagram_export.zip", buf.getvalue())
    by_id = {i["id"]: i for i in items}
    assert set(by_id.keys()) == {"ABC123456", "XYZ987654"}
    assert by_id["ABC123456"]["collection"] == "Pasta Recipes"
    assert by_id["ABC123456"]["author_handle"] == "@chef_maria"
    assert by_id["XYZ987654"]["collection"] == "Saved"


def test_health_and_seeded_status(client: TestClient):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["ok"] is True

    st = client.get("/api/status")
    assert st.status_code == 200
    body = st.json()
    assert body["total_reels"] == 8
    assert body["indexed_reels"] == 8
    assert len(body["collections"]) >= 4


def test_keyword_search_matches_video_content_absent_from_caption(client: TestClient):
    # "gochugaru" is only in the video transcript & on-screen text, NOT the Instagram caption
    res = client.get("/api/search", params={"q": "gochugaru", "mode": "keyword", "scope": "video"})
    assert res.status_code == 200
    data = res.json()
    assert data["total"] == 1
    hit = data["items"][0]
    assert hit["id"] == "DEMO_CHILI_01"
    assert any(r in hit["match_reasons"] for r in ("Spoken Audio", "On-Screen Text"))
    assert "<mark>" in hit["snippet_html"]

    # Searching caption-only for "gochugaru" should NOT match it
    cap_only = client.get("/api/search", params={"q": "gochugaru", "mode": "keyword", "scope": "caption"})
    assert cap_only.status_code == 200
    assert cap_only.json()["total"] == 0


def test_semantic_and_hybrid_search_ranking(client: TestClient):
    # Conceptual query whose exact wording isn't in the caption
    res = client.get(
        "/api/search",
        params={"q": "sore upper back posture exercises at work", "mode": "semantic"},
    )
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) >= 1
    assert items[0]["id"] == "DEMO_NECK_03"

    # Hybrid query for skincare
    res2 = client.get(
        "/api/search",
        params={"q": "peeling irritated face after tretinoin", "mode": "hybrid"},
    )
    assert res2.status_code == 200
    assert res2.json()["items"][0]["id"] == "DEMO_SKIN_05"


def test_url_import_update_and_delete_flow(client: TestClient):
    imp = client.post(
        "/api/import/urls",
        json={
            "urls": ["https://www.instagram.com/reel/TESTREEL999/"],
            "collection": "Baking",
            "caption": "Flaky sourdough croissants made at home",
            "notes": "Try for Christmas morning brunch",
            "analyze_now": False,
        },
    )
    assert imp.status_code == 200
    assert imp.json()["added"] == 1

    # Immediately searchable by caption & notes
    sr = client.get("/api/search", params={"q": "sourdough croissants brunch", "mode": "hybrid"})
    assert sr.status_code == 200
    assert any(i["id"] == "TESTREEL999" for i in sr.json()["items"])

    # Update collection & notes
    upd = client.patch(
        "/api/reels/TESTREEL999",
        json={"collection": "Weekend Baking", "notes": "Use European butter"},
    )
    assert upd.status_code == 200
    assert upd.json()["collection"] == "Weekend Baking"

    # Delete
    dl = client.delete("/api/reels/TESTREEL999")
    assert dl.status_code == 200
    assert client.get("/api/reels/TESTREEL999").status_code == 404


def test_extension_sync_and_export_upload_endpoints(client: TestClient):
    ext = client.post(
        "/api/import/extension",
        json={
            "analyze_now": False,
            "reels": [
                {
                    "url": "https://www.instagram.com/reel/EXTSYNC111/",
                    "author_handle": "@decorstudio",
                    "caption": "Mid-century oak entryway bench makeover",
                    "collection": "Home & Decor",
                }
            ],
        },
    )
    assert ext.status_code == 200
    assert ext.json()["added"] == 1

    export_payload = json.dumps(
        {
            "saved_saved_media": [
                {
                    "title": "travel_nomad",
                    "string_map_data": {
                        "Saved on": {
                            "href": "https://www.instagram.com/reel/EXPORT222/",
                            "timestamp": 1734000000,
                        }
                    },
                }
            ]
        }
    ).encode("utf-8")

    exp = client.post(
        "/api/import/export",
        files={"file": ("saved_posts.json", export_payload, "application/json")},
        data={"analyze_now": "false"},
    )
    assert exp.status_code == 200
    assert exp.json()["added"] == 1
    assert client.get("/api/reels/EXPORT222").status_code == 200


def test_token_auth_protection(tmp_path: Path):
    settings = Settings(
        data_dir=tmp_path / "data_auth",
        gemini_api_key="",
        auto_seed_demo=False,
        vault_access_token="secret-vault-123",
    )
    app = create_app(settings)
    with TestClient(app) as tc:
        assert tc.get("/api/status").status_code == 401
        assert tc.get("/api/status", headers={"X-Vault-Token": "wrong"}).status_code == 401
        assert tc.get("/api/status", headers={"X-Vault-Token": "secret-vault-123"}).status_code == 200


def test_gemini_4_hydrogen_model_and_adjustable_thinking_levels(client: TestClient):
    from google.genai import types
    from backend.processor import build_gemini_analysis_config

    st = client.get("/api/status").json()
    assert st["gemini_model"] == "gemini-4-hydrogen"
    assert st["gemini_thinking_level"] == "high"
    assert st["supported_thinking_levels"] == ["low", "medium", "high", "xhigh"]

    # Runtime update via PATCH /api/settings persists
    for level in ("low", "medium", "xhigh", "high"):
        upd = client.patch("/api/settings", json={"thinking_level": level})
        assert upd.status_code == 200
        assert upd.json()["thinking_level"] == level
        assert client.get("/api/settings").json()["thinking_level"] == level

    # Gemini 4 Hydrogen rejects MINIMAL thinking level
    bad = client.patch("/api/settings", json={"thinking_level": "minimal"})
    assert bad.status_code == 422
    with pytest.raises(ValueError):
        build_gemini_analysis_config("minimal")

    # Verify GenerateContentConfig uses ThinkingLevel and omits deprecated sampling params
    cfg = build_gemini_analysis_config("xhigh")
    assert cfg.thinking_config.thinking_level == types.ThinkingLevel.XHIGH
    assert cfg.temperature is None
    assert cfg.top_p is None
    assert cfg.top_k is None


def test_mobile_ios_shortcut_and_android_share_target(client: TestClient):
    # iOS Shortcut POST with wrapped share text
    resp = client.post(
        "/api/import/shortcut",
        json={
            "url": "Check out this reel! https://www.instagram.com/reel/IOS987654/?igsh=xyz",
            "collection": "Recipes",
            "analyze_now": False,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["added"] == 1
    assert resp.json()["reel_ids"] == ["IOS987654"]

    # Android Chrome Web Share Target /share extracting URL from text param
    share = client.get(
        "/share",
        params={"text": "Watch this https://www.instagram.com/reel/PIX123456/?igsh=abc"},
        follow_redirects=False,
    )
    assert share.status_code == 307
    assert "https%3A%2F%2Fwww.instagram.com%2Freel%2FPIX123456%2F" in share.headers["location"]
