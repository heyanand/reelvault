// ReelVault Frontend Application (Vanilla ES Module)

const THINKING_HINTS = {
  low: "Low: Fastest and lowest cost — ideal for high-volume bulk imports.",
  medium: "Medium: Faster turnaround with solid speech, OCR, and visual summaries.",
  high: "High (default): Best balance of visual detail, OCR accuracy, and reasoning for reels.",
  xhigh: "XHigh: Deepest multi-step reasoning for dense tutorials, recipes, or rapid-cut videos.",
};

const state = {
  query: "",
  mode: "hybrid",
  scope: "all",
  collection: "all",
  sort: "relevance",
  thinkingLevel: "high",
  status: null,
  activeReelId: null,
  pollTimer: null,
  token: localStorage.getItem("reelvault_token") || "",
};

const $ = (id) => document.getElementById(id);

const els = {
  searchInput: $("search-input"),
  btnClearSearch: $("btn-clear-search"),
  modeSegmented: $("mode-segmented"),
  scopeSegmented: $("scope-segmented"),
  sortSelect: $("sort-select"),
  quickPrompts: $("quick-prompts"),
  collectionsStrip: $("collections-strip"),
  collectionsDatalist: $("collections-datalist"),
  resultsMeta: $("results-meta"),
  reelsGrid: $("reels-grid"),
  emptyState: $("empty-state"),
  emptyTitle: $("empty-title"),
  emptyDesc: $("empty-desc"),
  statusDot: $("status-dot"),
  statusLabel: $("status-label"),
  toastContainer: $("toast-container"),

  // Detail modal
  detailModal: $("detail-modal"),
  detailCollectionBadge: $("detail-collection-badge"),
  detailAuthor: $("detail-author"),
  detailDate: $("detail-date"),
  detailThumb: $("detail-thumb"),
  detailDuration: $("detail-duration"),
  detailStatus: $("detail-status"),
  detailIgLink: $("detail-ig-link"),
  detailError: $("detail-error"),
  detailTitle: $("detail-title"),
  detailSummary: $("detail-summary"),
  detailTags: $("detail-tags"),
  detailOnscreen: $("detail-onscreen"),
  detailTranscript: $("detail-transcript"),
  detailVisuals: $("detail-visuals"),
  detailMoments: $("detail-moments"),
  detailCaption: $("detail-caption"),
  editCollection: $("edit-collection"),
  editNotes: $("edit-notes"),
  detailEditForm: $("detail-edit-form"),
  btnReanalyzeReel: $("btn-reanalyze-reel"),
  btnDeleteReel: $("btn-delete-reel"),

  // Import modal
  importModal: $("import-modal"),
  formImportUrls: $("form-import-urls"),
  inputUrls: $("input-urls"),
  inputUrlCollection: $("input-url-collection"),
  inputUrlNotes: $("input-url-notes"),
  inputUrlCaption: $("input-url-caption"),
  formImportExport: $("form-import-export"),
  exportDropzone: $("export-dropzone"),
  inputExportFile: $("input-export-file"),
  dropzoneFilename: $("dropzone-filename"),
  inputExportAnalyze: $("input-export-analyze"),
  paneMobile: $("pane-import-mobile"),
  shortcutUrlDisplay: $("shortcut-url-display"),
  paneExtension: $("pane-import-extension"),
  serverUrlDisplay: $("server-url-display"),
  importFeedback: $("import-feedback"),

  // Status modal
  statusModal: $("status-modal"),
  aiModeBanner: $("ai-mode-banner"),
  thinkingSegmented: $("thinking-segmented"),
  thinkingBadge: $("thinking-level-badge"),
  thinkingHint: $("thinking-hint"),
  statTotal: $("stat-total"),
  statIndexed: $("stat-indexed"),
  statProcessing: $("stat-processing"),
  statErrors: $("stat-errors"),
  inputVaultToken: $("input-vault-token"),
};

function apiHeaders(extra = {}) {
  const headers = { ...extra };
  if (state.token) {
    headers["X-Vault-Token"] = state.token;
  }
  return headers;
}

async function apiFetch(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: apiHeaders(options.headers || {}),
  });
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data.detail) detail = data.detail;
    } catch {
      // ignore json parse error
    }
    throw new Error(detail);
  }
  return res.json();
}

function showToast(message) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = message;
  els.toastContainer.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 220ms ease";
    setTimeout(() => el.remove(), 240);
  }, 3000);
}

function formatDuration(sec) {
  if (!sec || Number.isNaN(sec)) return "";
  const total = Math.round(sec);
  const mins = Math.floor(total / 60);
  const rem = total % 60;
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

function formatDate(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function renderThinkingLevelUI(level) {
  const normalized = (level || "high").toLowerCase();
  state.thinkingLevel = normalized;
  els.thinkingBadge.textContent = normalized;
  els.thinkingHint.textContent = THINKING_HINTS[normalized] || THINKING_HINTS.high;
  els.thinkingSegmented.querySelectorAll("[data-thinking]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.thinking === normalized);
  });
}

// Fetch system status & collections
async function refreshStatus() {
  try {
    const data = await apiFetch("/api/status");
    state.status = data;
    renderStatusUI(data);
    renderCollections(data.collections, data.total_reels);

    const activeJobs = (data.processing_reels || 0) + (data.pending_reels || 0);
    if (activeJobs > 0 && !state.pollTimer) {
      state.pollTimer = setInterval(async () => {
        await refreshStatus();
        await runSearch();
      }, 3500);
    } else if (activeJobs === 0 && state.pollTimer) {
      clearInterval(state.pollTimer);
      state.pollTimer = null;
    }
  } catch (err) {
    els.statusLabel.textContent = "Connect error";
    console.error("Status error:", err);
  }
}

function renderStatusUI(data) {
  const queued = (data.processing_reels || 0) + (data.pending_reels || 0);
  const level = data.gemini_thinking_level || "high";
  renderThinkingLevelUI(level);

  els.statusDot.className = "status-dot";
  if (queued > 0) {
    els.statusDot.classList.add("busy");
    els.statusLabel.textContent = `Indexing ${queued}…`;
  } else if (data.gemini_configured) {
    els.statusDot.classList.add("gemini");
    els.statusLabel.textContent = `Hydrogen (${level}) · ${data.total_reels}`;
  } else {
    els.statusDot.classList.add("local");
    els.statusLabel.textContent = `Local Mode · ${data.total_reels} reels`;
  }

  els.statTotal.textContent = data.total_reels;
  els.statIndexed.textContent = data.indexed_reels;
  els.statProcessing.textContent = queued;
  els.statErrors.textContent = data.error_reels;

  if (data.gemini_configured) {
    els.aiModeBanner.className = "status-banner gemini";
    els.aiModeBanner.innerHTML = `<strong>Gemini 4 Hydrogen Connected</strong><br/>Analyzing videos with <code>${escapeHtml(data.gemini_model)}</code> (thinking: <code>${escapeHtml(level)}</code>) and semantic search via <code>${escapeHtml(data.gemini_embed_model)}</code>.${
      data.cookies_configured
        ? " Instagram <code>cookies.txt</code> detected."
        : " Tip: place Instagram <code>cookies.txt</code> in <code>data/cookies.txt</code> if downloads hit rate limits."
    }`;
  } else {
    els.aiModeBanner.className = "status-banner local";
    els.aiModeBanner.innerHTML = `<strong>Running in Local Demo / Fallback Mode</strong><br/>Hybrid keyword + local semantic search is active right now. Add <code>GEMINI_API_KEY</code> to your <code>.env</code> file to automatically analyze imported reels with <code>${escapeHtml(data.gemini_model)}</code> (thinking: <code>${escapeHtml(level)}</code>) and Gemini semantic embeddings.`;
  }
}

function renderCollections(collections, totalCount) {
  const pills = [{ name: "all", label: "All Saved", count: totalCount }];
  for (const c of collections) {
    pills.push({ name: c.name, label: c.name, count: c.count });
  }

  els.collectionsStrip.innerHTML = pills
    .map(
      (p) => `
      <button
        type="button"
        class="collection-pill ${state.collection === p.name ? "active" : ""}"
        data-collection="${escapeHtml(p.name)}"
        role="tab"
        aria-selected="${state.collection === p.name}"
      >
        <span>${escapeHtml(p.label)}</span>
        <span class="pill-count">${p.count}</span>
      </button>
    `
    )
    .join("");

  els.collectionsDatalist.innerHTML = collections
    .map((c) => `<option value="${escapeHtml(c.name)}"></option>`)
    .join("");
}

// Search & Render Grid
let searchDebounce = null;

async function runSearch() {
  const params = new URLSearchParams({
    q: state.query,
    mode: state.mode,
    scope: state.scope,
    sort: state.sort,
    limit: "80",
  });
  if (state.collection && state.collection !== "all") {
    params.set("collection", state.collection);
  }

  try {
    const res = await apiFetch(`/api/search?${params.toString()}`);
    renderResults(res);
  } catch (err) {
    showToast(err.message);
  }
}

function renderResults(res) {
  const hasQuery = Boolean(res.query);
  els.quickPrompts.classList.toggle("hidden", hasQuery);
  els.btnClearSearch.classList.toggle("hidden", !hasQuery);

  if (hasQuery) {
    els.resultsMeta.textContent = `${res.total} match${res.total === 1 ? "" : "es"} · ${res.took_ms} ms`;
  } else {
    els.resultsMeta.textContent = `${res.total} saved reel${res.total === 1 ? "" : "s"}`;
  }

  if (!res.items.length) {
    els.reelsGrid.innerHTML = "";
    els.emptyState.classList.remove("hidden");
    els.emptyTitle.textContent = hasQuery
      ? `No reels matched “${res.query}”`
      : "Your ReelVault is empty";
    els.emptyDesc.textContent = hasQuery
      ? "Try Hybrid mode, search across Everything, or clear the active collection filter."
      : "Import your Instagram saved export, paste a reel link, or sync from the Chrome extension.";
    return;
  }

  els.emptyState.classList.add("hidden");
  els.reelsGrid.innerHTML = res.items.map((item) => renderReelCard(item, hasQuery)).join("");
}

function renderReelCard(item, hasQuery) {
  const dur = formatDuration(item.duration_sec);
  const thumbHtml = item.thumbnail_url
    ? `<img src="${escapeHtml(item.thumbnail_url)}" alt="${escapeHtml(item.title)}" loading="lazy" />`
    : `<div class="card-media-placeholder">
         <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="2" y="2" width="20" height="20" rx="4"/><polygon points="10 8 16 12 10 16 10 8"/></svg>
         <span>${escapeHtml(item.id)}</span>
       </div>`;

  const reasonsHtml = [];
  if (hasQuery && item.match_reasons?.length) {
    for (const reason of item.match_reasons) {
      let cls = "reason-tag";
      if (["Spoken Audio", "On-Screen Text", "Visuals"].includes(reason)) {
        cls += " video-match";
      } else if (reason === "Semantic Match") {
        cls += " semantic-match";
      }
      reasonsHtml.push(`<span class="${cls}">${escapeHtml(reason)}</span>`);
    }
  } else if (item.status && item.status !== "indexed") {
    const cls = item.status === "error" ? "reason-tag status-error" : "reason-tag status-pending";
    reasonsHtml.push(`<span class="${cls}">${escapeHtml(item.status)}</span>`);
  } else if (item.tags?.length) {
    for (const tag of item.tags.slice(0, 2)) {
      reasonsHtml.push(`<span class="reason-tag">#${escapeHtml(tag)}</span>`);
    }
  }

  const scorePill =
    hasQuery && item.score > 0
      ? `<span class="card-score" title="Match score">${Math.round(item.score)}%</span>`
      : "";

  return `
    <article class="reel-card" data-reel-id="${escapeHtml(item.id)}" tabindex="0" role="button" aria-label="Open ${escapeHtml(item.title)}">
      <div class="card-media">
        ${thumbHtml}
        <div class="card-scrim"></div>
        <div class="card-top-row">
          <span class="card-collection">${escapeHtml(item.collection || "Saved")}</span>
          ${scorePill}
        </div>
        <div class="card-bottom-row">
          <span class="card-author">${escapeHtml(item.author_handle || "Instagram Reel")}</span>
          ${dur ? `<span class="card-duration">${dur}</span>` : ""}
        </div>
      </div>
      <div class="card-content">
        <h3 class="card-title">${escapeHtml(item.title || item.id)}</h3>
        <p class="card-snippet">${item.snippet_html || escapeHtml(item.summary || item.caption || "Queued for video indexing…")}</p>
        <div class="match-reasons">${reasonsHtml.join("")}</div>
      </div>
    </article>
  `;
}

// Reel Detail Modal
async function openReelDetail(reelId) {
  try {
    const reel = await apiFetch(`/api/reels/${encodeURIComponent(reelId)}`);
    state.activeReelId = reel.id;

    els.detailCollectionBadge.textContent = reel.collection || "Saved";
    els.detailAuthor.textContent = reel.author_handle || reel.author_name || "Instagram Creator";
    els.detailDate.textContent = reel.saved_at ? `Saved ${formatDate(reel.saved_at)}` : "";

    if (reel.thumbnail_url) {
      els.detailThumb.src = reel.thumbnail_url;
      els.detailThumb.alt = reel.title || "Reel thumbnail";
      els.detailThumb.classList.remove("hidden");
    } else {
      els.detailThumb.src = "/assets/icons/icon-512.png";
      els.detailThumb.alt = "Reel placeholder";
    }

    const dur = formatDuration(reel.duration_sec);
    els.detailDuration.textContent = dur;
    els.detailDuration.classList.toggle("hidden", !dur);

    els.detailStatus.textContent = reel.status;
    els.detailStatus.classList.toggle("hidden", reel.status === "indexed");

    els.detailIgLink.href = reel.url;
    els.detailError.textContent = reel.error_message || "";
    els.detailError.classList.toggle("hidden", !reel.error_message);

    els.detailTitle.textContent = reel.title || `Reel ${reel.id}`;
    els.detailSummary.textContent =
      reel.summary || "No AI summary yet. Connect GEMINI_API_KEY and click Re-analyze video.";

    els.detailTags.innerHTML = (reel.tags || [])
      .map((t) => `<button type="button" class="tag-chip" data-tag="${escapeHtml(t)}">#${escapeHtml(t)}</button>`)
      .join("");

    els.detailOnscreen.textContent = reel.on_screen_text || "No on-screen text detected yet.";
    els.detailTranscript.textContent = reel.transcript || "No spoken audio transcript available yet.";
    els.detailVisuals.textContent = reel.visual_description || "No visual scene notes available yet.";
    els.detailCaption.textContent = reel.caption || "No Instagram caption stored.";

    if (reel.key_moments?.length) {
      els.detailMoments.innerHTML = reel.key_moments
        .map(
          (m) => `
          <li class="moment-item">
            <span class="moment-time">${escapeHtml(m.timestamp)}</span>
            <span>${escapeHtml(m.description)}</span>
          </li>`
        )
        .join("");
    } else {
      els.detailMoments.innerHTML = `<li class="moment-item"><span>No timestamped key moments indexed yet.</span></li>`;
    }

    els.editCollection.value = reel.collection || "Saved";
    els.editNotes.value = reel.notes || "";

    switchDetailTab("video");
    els.detailModal.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  } catch (err) {
    showToast(err.message);
  }
}

function closeModal(modalEl) {
  modalEl.classList.add("hidden");
  if (
    els.detailModal.classList.contains("hidden") &&
    els.importModal.classList.contains("hidden") &&
    els.statusModal.classList.contains("hidden")
  ) {
    document.body.style.overflow = "";
  }
}

function switchDetailTab(tabName) {
  document.querySelectorAll("[data-detail-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.detailTab === tabName);
  });
  $("panel-video").classList.toggle("hidden", tabName !== "video");
  $("panel-moments").classList.toggle("hidden", tabName !== "moments");
  $("panel-caption").classList.toggle("hidden", tabName !== "caption");
}

function switchImportTab(tabName) {
  document.querySelectorAll("[data-import-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.importTab === tabName);
  });
  els.formImportUrls.classList.toggle("hidden", tabName !== "url");
  els.formImportExport.classList.toggle("hidden", tabName !== "export");
  els.paneMobile.classList.toggle("hidden", tabName !== "mobile");
  els.paneExtension.classList.toggle("hidden", tabName !== "extension");
  els.importFeedback.classList.add("hidden");
}

function showImportFeedback(message, type = "success") {
  els.importFeedback.textContent = message;
  els.importFeedback.className = `import-feedback ${type}`;
  els.importFeedback.classList.remove("hidden");
}

async function copyText(text, label) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(`${label} copied to clipboard`);
  } catch {
    showToast(text);
  }
}

// Event Listeners
function bindEvents() {
  els.searchInput.addEventListener("input", () => {
    state.query = els.searchInput.value;
    clearTimeout(searchDebounce);
    searchDebounce = setTimeout(runSearch, 140);
  });

  els.btnClearSearch.addEventListener("click", () => {
    state.query = "";
    els.searchInput.value = "";
    els.searchInput.focus();
    runSearch();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "TEXTAREA") {
      e.preventDefault();
      els.searchInput.focus();
    } else if (e.key === "Escape") {
      closeModal(els.detailModal);
      closeModal(els.importModal);
      closeModal(els.statusModal);
    }
  });

  els.modeSegmented.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-mode]");
    if (!btn) return;
    state.mode = btn.dataset.mode;
    els.modeSegmented.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    runSearch();
  });

  els.scopeSegmented.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-scope]");
    if (!btn) return;
    state.scope = btn.dataset.scope;
    els.scopeSegmented.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
    runSearch();
  });

  els.sortSelect.addEventListener("change", () => {
    state.sort = els.sortSelect.value;
    runSearch();
  });

  els.quickPrompts.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-query]");
    if (!chip) return;
    state.query = chip.dataset.query;
    els.searchInput.value = state.query;
    runSearch();
  });

  els.collectionsStrip.addEventListener("click", (e) => {
    const pill = e.target.closest("[data-collection]");
    if (!pill) return;
    state.collection = pill.dataset.collection;
    els.collectionsStrip.querySelectorAll(".collection-pill").forEach((b) => {
      const active = b === pill;
      b.classList.toggle("active", active);
      b.setAttribute("aria-selected", String(active));
    });
    runSearch();
  });

  els.reelsGrid.addEventListener("click", (e) => {
    const card = e.target.closest(".reel-card");
    if (card) openReelDetail(card.dataset.reelId);
  });

  els.reelsGrid.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      const card = e.target.closest(".reel-card");
      if (card) {
        e.preventDefault();
        openReelDetail(card.dataset.reelId);
      }
    }
  });

  $("btn-close-detail").addEventListener("click", () => closeModal(els.detailModal));
  els.detailModal.addEventListener("click", (e) => {
    if (e.target === els.detailModal) closeModal(els.detailModal);
  });

  document.querySelectorAll("[data-detail-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchDetailTab(btn.dataset.detailTab));
  });

  els.detailTags.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-tag]");
    if (!chip) return;
    state.query = chip.dataset.tag;
    els.searchInput.value = state.query;
    closeModal(els.detailModal);
    runSearch();
  });

  els.detailEditForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeReelId) return;
    try {
      await apiFetch(`/api/reels/${encodeURIComponent(state.activeReelId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          collection: els.editCollection.value.trim() || "Saved",
          notes: els.editNotes.value.trim(),
        }),
      });
      showToast("Saved notes & refreshed search index");
      await refreshStatus();
      await runSearch();
      els.detailCollectionBadge.textContent = els.editCollection.value.trim() || "Saved";
    } catch (err) {
      showToast(err.message);
    }
  });

  els.btnReanalyzeReel.addEventListener("click", async () => {
    if (!state.activeReelId) return;
    try {
      const res = await apiFetch(`/api/reels/${encodeURIComponent(state.activeReelId)}/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ thinking_level: state.thinkingLevel }),
      });
      showToast(res.message || "Queued reel for video re-analysis");
      await refreshStatus();
    } catch (err) {
      showToast(err.message);
    }
  });

  els.btnDeleteReel.addEventListener("click", async () => {
    if (!state.activeReelId) return;
    try {
      await apiFetch(`/api/reels/${encodeURIComponent(state.activeReelId)}`, {
        method: "DELETE",
      });
      closeModal(els.detailModal);
      showToast("Reel removed from vault");
      await refreshStatus();
      await runSearch();
    } catch (err) {
      showToast(err.message);
    }
  });

  // Import modal
  const openImport = (tab = "url") => {
    els.serverUrlDisplay.textContent = window.location.origin;
    els.shortcutUrlDisplay.textContent = `${window.location.origin}/api/import/shortcut`;
    switchImportTab(tab);
    els.importModal.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  };

  $("btn-open-import").addEventListener("click", () => openImport("url"));
  $("btn-empty-import").addEventListener("click", () => openImport("export"));
  $("btn-close-import").addEventListener("click", () => closeModal(els.importModal));
  els.importModal.addEventListener("click", (e) => {
    if (e.target === els.importModal) closeModal(els.importModal);
  });

  document.querySelectorAll("[data-import-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchImportTab(btn.dataset.importTab));
  });

  els.formImportUrls.addEventListener("submit", async (e) => {
    e.preventDefault();
    const urls = els.inputUrls.value
      .split(/[\n,\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!urls.length) {
      showImportFeedback("Please paste at least one Instagram Reel URL.", "error");
      return;
    }
    try {
      const res = await apiFetch("/api/import/urls", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          urls,
          collection: els.inputUrlCollection.value.trim() || "Saved",
          notes: els.inputUrlNotes.value.trim(),
          caption: els.inputUrlCaption.value.trim(),
          analyze_now: true,
        }),
      });
      showImportFeedback(res.message || "Reels added to queue!", "success");
      els.inputUrls.value = "";
      els.inputUrlNotes.value = "";
      els.inputUrlCaption.value = "";
      await refreshStatus();
      await runSearch();
    } catch (err) {
      showImportFeedback(err.message, "error");
    }
  });

  els.inputExportFile.addEventListener("change", () => {
    const file = els.inputExportFile.files?.[0];
    els.dropzoneFilename.textContent = file ? file.name : "Choose Instagram export file (.json or .zip)";
  });

  ["dragenter", "dragover"].forEach((evt) => {
    els.exportDropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      els.exportDropzone.classList.add("dragover");
    });
  });

  ["dragleave", "drop"].forEach((evt) => {
    els.exportDropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      els.exportDropzone.classList.remove("dragover");
    });
  });

  els.exportDropzone.addEventListener("drop", (e) => {
    const file = e.dataTransfer?.files?.[0];
    if (file) {
      const dt = new DataTransfer();
      dt.items.add(file);
      els.inputExportFile.files = dt.files;
      els.dropzoneFilename.textContent = file.name;
    }
  });

  els.formImportExport.addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = els.inputExportFile.files?.[0];
    if (!file) {
      showImportFeedback("Please select saved_posts.json, saved_collections.json, or a .zip archive.", "error");
      return;
    }
    const fd = new FormData();
    fd.append("file", file);
    fd.append("analyze_now", String(els.inputExportAnalyze.checked));
    try {
      const res = await apiFetch("/api/import/export", {
        method: "POST",
        body: fd,
      });
      showImportFeedback(res.message, "success");
      await refreshStatus();
      await runSearch();
    } catch (err) {
      showImportFeedback(err.message, "error");
    }
  });

  $("btn-copy-server-url").addEventListener("click", () => copyText(window.location.origin, "Server URL"));
  $("btn-copy-shortcut-url").addEventListener("click", () =>
    copyText(`${window.location.origin}/api/import/shortcut`, "iOS Shortcut URL")
  );

  // Status & AI Settings modal
  $("btn-open-status").addEventListener("click", async () => {
    els.inputVaultToken.value = state.token;
    await refreshStatus();
    els.statusModal.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  });

  $("btn-close-status").addEventListener("click", () => closeModal(els.statusModal));
  els.statusModal.addEventListener("click", (e) => {
    if (e.target === els.statusModal) closeModal(els.statusModal);
  });

  // Adjustable Gemini 4 Hydrogen Thinking Level selector
  els.thinkingSegmented.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-thinking]");
    if (!btn) return;
    const nextLevel = btn.dataset.thinking;
    renderThinkingLevelUI(nextLevel);
    try {
      const updated = await apiFetch("/api/settings", {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ thinking_level: nextLevel }),
      });
      renderThinkingLevelUI(updated.thinking_level);
      showToast(`Gemini 4 Hydrogen thinking level set to ${updated.thinking_level}`);
      await refreshStatus();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-analyze-pending").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/analyze-pending", { method: "POST" });
      showToast(`Queued ${res.queued} reels (thinking: ${res.thinking_level})`);
      await refreshStatus();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-reindex-all").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/reindex", { method: "POST" });
      showToast(`Re-indexed ${res.reindexed} reels (${res.embedding_model})`);
      await refreshStatus();
      await runSearch();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-seed-demo").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/seed-demo", { method: "POST" });
      showToast(`Added ${res.added} demo reels`);
      await refreshStatus();
      await runSearch();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-clear-demo").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/admin/demo", { method: "DELETE" });
      showToast(`Removed ${res.removed} demo reels`);
      await refreshStatus();
      await runSearch();
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-save-token").addEventListener("click", async () => {
    state.token = els.inputVaultToken.value.trim();
    if (state.token) {
      localStorage.setItem("reelvault_token", state.token);
    } else {
      localStorage.removeItem("reelvault_token");
    }
    showToast("Access token saved");
    await refreshStatus();
    await runSearch();
  });

  $("btn-reset-filters").addEventListener("click", () => {
    state.query = "";
    state.mode = "hybrid";
    state.scope = "all";
    state.collection = "all";
    state.sort = "relevance";
    els.searchInput.value = "";
    els.sortSelect.value = "relevance";
    els.modeSegmented.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === "hybrid"));
    els.scopeSegmented.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.scope === "all"));
    refreshStatus();
    runSearch();
  });

  $("brand-home").addEventListener("click", (e) => {
    e.preventDefault();
    $("btn-reset-filters").click();
  });
}

function handleShareTargetParam() {
  const params = new URLSearchParams(window.location.search);
  const shared = params.get("share");
  if (shared) {
    els.inputUrls.value = shared;
    els.serverUrlDisplay.textContent = window.location.origin;
    els.shortcutUrlDisplay.textContent = `${window.location.origin}/api/import/shortcut`;
    switchImportTab("url");
    els.importModal.classList.remove("hidden");
    window.history.replaceState({}, "", "/");
  }
}

async function init() {
  bindEvents();
  handleShareTargetParam();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  await refreshStatus();
  await runSearch();
}

init();
