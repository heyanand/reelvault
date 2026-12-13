// ReelVault Content Script for Instagram Web
(() => {
  const LINK_RE = /\/(?:reel|reels|p)\/([A-Za-z0-9_-]{5,32})/;
  let stopRequested = false;

  function detectCollectionName() {
    const path = window.location.pathname;
    if (!path.includes("/saved")) {
      return "Saved";
    }
    // Try heading elements commonly used by Instagram for saved collection titles
    const headings = Array.from(document.querySelectorAll("main h1, main h2, header h1, header h2"));
    for (const h of headings) {
      const txt = (h.textContent || "").trim();
      if (
        txt &&
        txt.length <= 60 &&
        !["saved", "all posts", "collections", "instagram"].includes(txt.toLowerCase())
      ) {
        return txt;
      }
    }
    // Fallback to URL slug e.g. /username/saved/quick-dinners/123456/
    const parts = path.split("/").filter(Boolean);
    const savedIdx = parts.indexOf("saved");
    if (savedIdx !== -1 && parts[savedIdx + 1] && parts[savedIdx + 1] !== "all-posts") {
      return decodeURIComponent(parts[savedIdx + 1]).replace(/[-_]+/g, " ");
    }
    return "Saved";
  }

  function extractSingleReelFromPage(collectionOverride) {
    const m = window.location.pathname.match(LINK_RE);
    if (!m) return null;
    const shortcode = m[1];
    const kind = window.location.pathname.includes("/p/") ? "p" : "reel";
    const url = `https://www.instagram.com/${kind}/${shortcode}/`;

    // Best-effort creator & caption extraction from current reel view
    let author = "";
    const authorLink = document.querySelector("article header a[href^='/'], main a[href^='/'][role='link']");
    if (authorLink) {
      const candidate = (authorLink.textContent || "").trim();
      if (candidate && !candidate.includes(" ")) {
        author = candidate.startsWith("@") ? candidate : `@${candidate}`;
      }
    }

    let caption = "";
    const metaDesc = document.querySelector("meta[name='description']")?.getAttribute("content") || "";
    const h1 = document.querySelector("article h1, main h1");
    if (h1 && h1.textContent.trim().length > 4) {
      caption = h1.textContent.trim();
    } else if (metaDesc) {
      caption = metaDesc.trim();
    }

    const img = document.querySelector("article video[poster], main video[poster], article img[srcset], main img[src]");
    const thumb = img?.getAttribute("poster") || img?.getAttribute("src") || "";

    return {
      shortcode,
      url,
      author_handle: author,
      caption,
      collection: collectionOverride || "Saved",
      thumbnail_url: thumb,
      saved_at: new Date().toISOString(),
    };
  }

  function collectVisibleReels(collectionOverride) {
    const collection = collectionOverride || detectCollectionName();
    const map = new Map();

    // Check if currently viewing a single reel/post
    const single = extractSingleReelFromPage(collection);
    if (single) {
      map.set(single.shortcode, single);
    }

    // Scan all grid links on saved / profile / collection pages
    const anchors = document.querySelectorAll("a[href*='/reel/'], a[href*='/reels/'], a[href*='/p/']");
    for (const a of anchors) {
      const href = a.getAttribute("href") || "";
      const m = href.match(LINK_RE);
      if (!m) continue;
      const shortcode = m[1];
      if (map.has(shortcode)) continue;

      const kind = href.includes("/p/") ? "p" : "reel";
      const img = a.querySelector("img");
      const thumb = img?.currentSrc || img?.src || "";
      const altCaption = (img?.alt || "").trim();

      map.set(shortcode, {
        shortcode,
        url: `https://www.instagram.com/${kind}/${shortcode}/`,
        author_handle: "",
        caption: altCaption && !altCaption.startsWith("Photo by") ? altCaption : altCaption,
        collection,
        thumbnail_url: thumb,
        saved_at: new Date().toISOString(),
      });
    }
    return Array.from(map.values());
  }

  async function autoScrollAndCollect(maxSteps = 20, collectionOverride = "") {
    stopRequested = false;
    const collected = new Map();
    const collection = collectionOverride || detectCollectionName();
    let stagnantPasses = 0;

    for (let step = 0; step < maxSteps; step++) {
      if (stopRequested) break;
      const beforeCount = collected.size;
      for (const item of collectVisibleReels(collection)) {
        if (!collected.has(item.shortcode)) {
          collected.set(item.shortcode, item);
        }
      }

      if (collected.size === beforeCount && step > 0) {
        stagnantPasses += 1;
        if (stagnantPasses >= 3) break;
      } else {
        stagnantPasses = 0;
      }

      window.scrollBy({ top: Math.round(window.innerHeight * 0.85), behavior: "smooth" });
      await new Promise((r) => setTimeout(r, 950));
    }

    return Array.from(collected.values());
  }

  // Listen for popup commands
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg?.type === "PING") {
      sendResponse({ ok: true, collection: detectCollectionName(), path: window.location.pathname });
      return true;
    }
    if (msg?.type === "SCAN_VISIBLE") {
      const reels = collectVisibleReels(msg.collection || "");
      sendResponse({ ok: true, reels, collection: msg.collection || detectCollectionName() });
      return true;
    }
    if (msg?.type === "AUTO_SCROLL_SCAN") {
      autoScrollAndCollect(msg.maxSteps || 20, msg.collection || "")
        .then((reels) => sendResponse({ ok: true, reels, collection: msg.collection || detectCollectionName() }))
        .catch((err) => sendResponse({ ok: false, error: err.message }));
      return true;
    }
    if (msg?.type === "STOP_SCAN") {
      stopRequested = true;
      sendResponse({ ok: true });
      return true;
    }
    return false;
  });

  // Inject subtle floating "Sync to ReelVault" button on /saved/ or /reel/ pages
  function ensureFloatingButton() {
    const path = window.location.pathname;
    const relevant = path.includes("/saved") || LINK_RE.test(path);
    let btn = document.getElementById("reelvault-fab");
    if (!relevant) {
      if (btn) btn.remove();
      return;
    }
    if (btn) return;

    btn = document.createElement("button");
    btn.id = "reelvault-fab";
    btn.type = "button";
    btn.textContent = "Sync to ReelVault";
    Object.assign(btn.style, {
      position: "fixed",
      right: "20px",
      bottom: "20px",
      zIndex: "99999",
      padding: "10px 16px",
      borderRadius: "999px",
      border: "1px solid rgba(255,255,255,0.22)",
      background: "#C8553D",
      color: "#FFFFFF",
      fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
      fontSize: "13px",
      fontWeight: "600",
      cursor: "pointer",
      boxShadow: "0 8px 24px rgba(27, 23, 20, 0.24)",
      transition: "transform 160ms ease, background 160ms ease",
    });

    btn.addEventListener("click", async () => {
      const original = btn.textContent;
      btn.textContent = "Syncing…";
      btn.disabled = true;
      try {
        const stored = await chrome.storage.sync.get({
          serverUrl: "http://localhost:8000",
          accessToken: "",
        });
        const reels = collectVisibleReels("");
        if (!reels.length) {
          btn.textContent = "No reels found here";
        } else {
          const headers = { "Content-Type": "application/json" };
          if (stored.accessToken) headers["X-Vault-Token"] = stored.accessToken;
          const base = stored.serverUrl.replace(/\/+$/, "");
          const res = await fetch(`${base}/api/import/extension`, {
            method: "POST",
            headers,
            body: JSON.stringify({ reels, analyze_now: true }),
          });
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          const data = await res.json();
          btn.textContent = `Synced ${data.added + data.updated} ✓`;
          btn.style.background = "#387255";
        }
      } catch (err) {
        btn.textContent = "Check ReelVault server";
        console.error("[ReelVault Sync]", err);
      } finally {
        setTimeout(() => {
          btn.textContent = original;
          btn.style.background = "#C8553D";
          btn.disabled = false;
        }, 2600);
      }
    });

    document.body.appendChild(btn);
  }

  ensureFloatingButton();
  // Watch SPA route changes on Instagram
  let lastPath = window.location.pathname;
  setInterval(() => {
    if (window.location.pathname !== lastPath) {
      lastPath = window.location.pathname;
      ensureFloatingButton();
    }
  }, 1200);
})();
