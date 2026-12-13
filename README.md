# ReelVault — Private Semantic & Keyword Search for Saved Instagram Reels

**ReelVault** is a self-hosted, cross-platform mobile PWA (iOS & Android) + Chrome extension that turns an unsearchable pile of saved Instagram Reels into an instant, searchable personal archive.

Unlike Instagram's native Saved tab, ReelVault indexes **both the Instagram caption AND what actually happens inside the video**—spoken audio transcripts, on-screen text (ingredients, product names, store names, steps), and visual scenes—powered by **Gemini 4 Hydrogen (`gemini-4-hydrogen`)** with **adjustable thinking levels** (`low`, `medium`, `high`, `xhigh`) and **hybrid BM25 + semantic vector search**.

---

## Features

- **Hybrid Semantic + Keyword Search (RRF)**: Combines SQLite FTS5 BM25 exact/prefix matching with dense semantic vector search (Gemini `gemini-embedding-001`, plus a built-in local concept-vector engine so demo/offline mode works out of the box).
- **Search by Scope & Provenance**: Filter across *Everything*, *Video Content only* (speech, on-screen text, visuals), or *Captions only*. Every result shows highlighted snippets and why it matched (`Spoken Audio`, `On-Screen Text`, `Visuals`, `Caption`, `Semantic Match`).
- **Gemini 4 Hydrogen Multimodal Video Understanding**: Downloads reels via `yt-dlp`, analyzes the full video with `gemini-4-hydrogen` (configurable `low`, `medium`, `high`, or `xhigh` thinking level via `.env` or live in the web UI) to extract title, summary, transcript, OCR on-screen text, visual description, topic tags, and timestamped key moments, then deletes the temporary MP4 to keep disk usage tiny.
- **Built for iPhone (iOS) & Android (Pixel / Chrome)**:
  - Responsive PWA with iOS safe-area insets, 180×180 `apple-touch-icon`, Android adaptive maskable icon, and 16px mobile inputs to prevent iOS Safari zoom.
  - **Android (Pixel / Chrome)**: Native PWA Share Target—install to Home Screen and share reels directly from Instagram to ReelVault.
  - **iPhone (iOS)**: Dedicated `/api/import/shortcut` endpoint for a 1-action **Apple Shortcut** in the native iOS Share Sheet inside Instagram.
- **3 Bulk & Ongoing Ingestion Workflows**:
  1. **Instagram Data Export (`.zip` / `saved_posts.json` / `saved_collections.json`)** — bulk-import an entire backlog safely with collections preserved.
  2. **Paste URLs & Mobile Share (iOS Shortcuts / Android Share Target)** — save new reels on the go.
  3. **Chrome Extension (`extension/`)** — browse `instagram.com/<username>/saved/` on desktop and click *Sync Visible Reels* or *Auto-Scroll & Sync Page* to push saved collections directly into ReelVault.

---

## Quick Start

### Option 1: Docker Compose (Recommended for Home Server / NAS)

```bash
cp .env.example .env
# Add your GEMINI_API_KEY in .env (from https://aistudio.google.com/apikey)
# Optionally set GEMINI_THINKING_LEVEL=high (low | medium | high | xhigh)
docker compose up -d --build
```

Open `http://localhost:8000` (or your server's LAN/Tailscale IP from your phone).

### Option 2: Run Directly with Python 3.12

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn backend.app:app --host 0.0.0.0 --port 8000
```

> **Tip:** Even before adding `GEMINI_API_KEY`, ReelVault launches with 8 pre-indexed demo reels and a local semantic fallback so you can test hybrid search right away. Once you add `GEMINI_API_KEY` and restart, open **Vault Status & AI Settings** to adjust the **Gemini 4 Hydrogen** thinking level (`low` / `medium` / `high` / `xhigh`) and click **Re-index All Embeddings** to upgrade embeddings to Gemini.

---

## Adjusting Gemini 4 Hydrogen Thinking Levels

You can choose the default thinking level in `.env` (`GEMINI_THINKING_LEVEL=high`) or switch it live at any time inside **Vault Status & AI Settings** (saved to SQLite across restarts):

| Level | Best For |
| --- | --- |
| `low` | Fastest, lowest-cost bulk indexing of large backlogs |
| `medium` | Quick turnaround with solid speech, OCR, and visual summaries |
| `high` *(default)* | Best balance of visual detail, OCR accuracy, and reasoning |
| `xhigh` | Deepest multi-step reasoning for dense tutorials, recipes, or rapid-cut reels |

---

## Using ReelVault on iPhone (iOS) & Pixel (Android)

### Network Access (Home Wi-Fi or Tailscale)
- **Home Wi-Fi**: Visit `http://<host-lan-ip>:8000` on your phone.
- **Anywhere via Tailscale**: Install [Tailscale](https://tailscale.com) on the host machine and your phones, then open `http://<tailscale-hostname>:8000`.

### iPhone (iOS Safari + Apple Shortcuts)
1. Open ReelVault in **Safari** and tap **Share → Add to Home Screen** to install the full-screen app.
2. To share directly from the Instagram app, open **Apple Shortcuts** → **+** → name it **Save to ReelVault**.
3. Tap the **ⓘ** button and enable **Show in Share Sheet** (accepts **URLs** and **Text**).
4. Add one action: **Get Contents of URL**:
   - **URL**: `http://<your-vault-host>:8000/api/import/shortcut`
   - **Method**: `POST`
   - **Request Body**: `JSON` → add Text field `url` = `Shortcut Input` (and optional `collection` = `Saved`).
   - *(Optional)* If `VAULT_ACCESS_TOKEN` is set, add header `X-Vault-Token: <your-token>`.

### Pixel / Android (Chrome PWA)
1. Open ReelVault in **Chrome** and tap **Menu (⋮) → Add to Home screen → Install**.
2. Inside Instagram, tap **Share → ReelVault** on any reel to send it directly into the importer.

---

## Installing the Chrome Extension

1. Open Chrome and navigate to `chrome://extensions`.
2. Turn on **Developer mode** (top right).
3. Click **Load unpacked** and choose the `extension/` folder inside this repo.
4. Open Instagram Web (`https://www.instagram.com/<username>/saved/`), click the **ReelVault Sync** icon, enter your server URL, and click **Auto-Scroll & Sync Page**.

---

## Exporting Your Full Saved Backlog from Instagram

1. In Instagram, go to **Settings & Activity → Accounts Center → Your information and permissions**.
2. Choose **Download your information → Some of your information**.
3. Select **Saved** and choose **JSON** format.
4. Once ready, upload the `.zip` archive (or `saved_posts.json` / `saved_collections.json`) in ReelVault's **Add Reels → Instagram Export** tab.

---

## Reliable `yt-dlp` Downloads

Instagram occasionally rate-limits anonymous video downloads. If you see download errors, export browser cookies for `instagram.com` in Netscape format and place the file at `data/cookies.txt` (or set `INSTAGRAM_COOKIES_FILE` in `.env`).

---

## Running Tests

```bash
pytest -v
```
