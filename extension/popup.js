// ReelVault Sync Popup Script

const serverUrlInput = document.getElementById("server-url");
const collectionInput = document.getElementById("collection-override");
const tokenInput = document.getElementById("access-token");
const btnSyncVisible = document.getElementById("btn-sync-visible");
const btnAutoScroll = document.getElementById("btn-autoscroll-sync");
const btnOpenVault = document.getElementById("btn-open-vault");
const pageHint = document.getElementById("page-hint");
const statusBox = document.getElementById("status-box");

function setStatus(message, kind = "info") {
  statusBox.textContent = message;
  statusBox.className = `status-box ${kind}`;
  statusBox.classList.remove("hidden");
}

function getServerBase() {
  return (serverUrlInput.value.trim() || "http://localhost:8000").replace(/\/+$/, "");
}

async function savePrefs() {
  await chrome.storage.sync.set({
    serverUrl: getServerBase(),
    accessToken: tokenInput.value.trim(),
  });
}

async function getActiveInstagramTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id || !tab.url?.includes("instagram.com")) {
    throw new Error("Open instagram.com (Saved Reels or a Reel page) in the active tab first.");
  }
  return tab;
}

async function pushReelsToVault(reels) {
  const base = getServerBase();
  const headers = { "Content-Type": "application/json" };
  const token = tokenInput.value.trim();
  if (token) headers["X-Vault-Token"] = token;

  const res = await fetch(`${base}/api/import/extension`, {
    method: "POST",
    headers,
    body: JSON.stringify({ reels, analyze_now: true }),
  });
  if (!res.ok) {
    let detail = `Server returned HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data.detail) detail = data.detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return res.json();
}

async function runSync(mode) {
  btnSyncVisible.disabled = true;
  btnAutoScroll.disabled = true;
  await savePrefs();

  try {
    const tab = await getActiveInstagramTab();
    setStatus(
      mode === "AUTO_SCROLL_SCAN"
        ? "Scrolling through saved reels on Instagram…"
        : "Scanning visible reels on this page…",
      "info"
    );

    const resp = await chrome.tabs.sendMessage(tab.id, {
      type: mode,
      collection: collectionInput.value.trim(),
      maxSteps: 20,
    });

    if (!resp?.ok) {
      throw new Error(resp?.error || "Could not read Instagram page. Reload Instagram and try again.");
    }
    if (!resp.reels?.length) {
      setStatus("No reel or post links found on this view. Open your Saved Reels grid first.", "err");
      return;
    }

    setStatus(`Found ${resp.reels.length} reels in "${resp.collection}". Uploading to ReelVault…`, "info");
    const result = await pushReelsToVault(resp.reels);
    setStatus(result.message || `Synced ${result.added + result.updated} reels!`, "ok");
  } catch (err) {
    setStatus(err.message, "err");
  } finally {
    btnSyncVisible.disabled = false;
    btnAutoScroll.disabled = false;
  }
}

async function init() {
  const stored = await chrome.storage.sync.get({
    serverUrl: "http://localhost:8000",
    accessToken: "",
  });
  serverUrlInput.value = stored.serverUrl;
  tokenInput.value = stored.accessToken;

  try {
    const tab = await getActiveInstagramTab();
    const ping = await chrome.tabs.sendMessage(tab.id, { type: "PING" });
    if (ping?.ok) {
      pageHint.textContent = `Connected to Instagram (${ping.collection}). Ready to sync!`;
    }
  } catch {
    // User is not on Instagram right now
  }
}

serverUrlInput.addEventListener("change", savePrefs);
tokenInput.addEventListener("change", savePrefs);
btnSyncVisible.addEventListener("click", () => runSync("SCAN_VISIBLE"));
btnAutoScroll.addEventListener("click", () => runSync("AUTO_SCROLL_SCAN"));
btnOpenVault.addEventListener("click", () => {
  chrome.tabs.create({ url: getServerBase() });
});

init();
