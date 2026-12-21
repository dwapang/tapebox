const state = {
  settings: null,
  currentInspect: null,
  jobs: [],
  activeView: "downloader",
  transferFilter: "all",
  searchQuery: "",
  urlTouched: false,
  eventSource: null,
  reconnectTimer: null,
  isShuttingDown: false,
  inspectSeq: 0,
  ytSearchSeq: 0,
  playerJob: null,
  ytPlayerItem: null,
  dragDepth: 0,
  ytQuery: "",
  ytLimit: 12,
  ytResults: [],
  ytSeenIds: new Set(),
  ytLoadingMore: false,
  ytHasMore: false,
};

const els = {
  appShell: document.querySelector(".app-shell"),
  navItems: Array.from(document.querySelectorAll(".nav-item[data-nav]")),
  navCountAll: document.getElementById("nav-count-all"),
  navCountActive: document.getElementById("nav-count-active"),
  navCountCompleted: document.getElementById("nav-count-completed"),
  openFolderSidebarBtn: document.getElementById("open-folder-sidebar-btn"),
  currentSaveDir: document.getElementById("current-save-dir"),
  changeFolderBtn: document.getElementById("change-folder-btn"),
  engineStatus: document.getElementById("engine-status"),
  engineStatusText: document.getElementById("engine-status-text"),
  quitBtn: document.getElementById("quit-btn"),

  mobileMenuBtn: document.getElementById("mobile-menu-btn"),
  topbarTitle: document.getElementById("topbar-title"),
  composerModeSwitch: document.getElementById("composer-mode-switch"),
  singleModeBtn: document.getElementById("single-mode-btn"),
  batchModeBtn: document.getElementById("batch-mode-btn"),
  topbarClearBtn: document.getElementById("topbar-clear-btn"),

  viewDownloader: document.getElementById("view-downloader"),
  viewSearch: document.getElementById("view-search"),
  viewTransfers: document.getElementById("view-transfers"),
  viewSettings: document.getElementById("view-settings"),

  ytSearchForm: document.getElementById("yt-search-form"),
  ytSearchInput: document.getElementById("yt-search-input"),
  ytSearchBtn: document.getElementById("yt-search-btn"),
  ytSearchError: document.getElementById("yt-search-error"),
  ytSearchLoading: document.getElementById("yt-search-loading"),
  ytSearchEmpty: document.getElementById("yt-search-empty"),
  ytResultsWrap: document.getElementById("yt-results-wrap"),
  ytResultsMeta: document.getElementById("yt-results-meta"),
  ytResultsGrid: document.getElementById("yt-results-grid"),
  ytScrollSentinel: document.getElementById("yt-scroll-sentinel"),
  ytMoreLoading: document.getElementById("yt-more-loading"),
  ytEndNote: document.getElementById("yt-end-note"),

  inspectForm: document.getElementById("inspect-form"),
  batchForm: document.getElementById("batch-form"),
  videoUrl: document.getElementById("video-url"),
  clearUrlBtn: document.getElementById("clear-url-btn"),
  pasteBtn: document.getElementById("paste-btn"),
  fetchBtn: document.getElementById("fetch-btn"),
  quickMp4Btn: document.getElementById("quick-mp4-btn"),
  quick1080Btn: document.getElementById("quick-1080-btn"),
  quickMp3Btn: document.getElementById("quick-mp3-btn"),
  urlError: document.getElementById("url-error"),
  inspectLoading: document.getElementById("inspect-loading"),
  inspectLoadingText: document.getElementById("inspect-loading-text"),

  batchUrls: document.getElementById("batch-urls"),
  batchError: document.getElementById("batch-error"),
  batchModeSelect: document.getElementById("batch-mode-select"),
  batchQualityWrap: document.getElementById("batch-quality-wrap"),
  batchQualitySelect: document.getElementById("batch-quality-select"),
  batchAudioWrap: document.getElementById("batch-audio-wrap"),
  batchAudioSelect: document.getElementById("batch-audio-select"),
  batchDownloadBtn: document.getElementById("batch-download-btn"),

  previewSection: document.getElementById("preview-section"),
  previewThumb: document.getElementById("preview-thumb"),
  previewDuration: document.getElementById("preview-duration"),
  previewSite: document.getElementById("preview-site"),
  loadPlaylistBtn: document.getElementById("load-playlist-btn"),
  previewHeading: document.getElementById("preview-heading"),
  previewUploader: document.getElementById("preview-uploader"),

  downloadOptionsForm: document.getElementById("download-options-form"),
  qualityPickerWrap: document.getElementById("quality-picker-wrap"),
  qualityTiles: document.getElementById("quality-tiles"),
  audioPickerWrap: document.getElementById("audio-picker-wrap"),
  clipRangeWrap: document.getElementById("clip-range-wrap"),
  clipStart: document.getElementById("clip-start"),
  clipEnd: document.getElementById("clip-end"),
  optThumbnail: document.getElementById("opt-thumbnail"),
  optMetadata: document.getElementById("opt-metadata"),
  optSubtitles: document.getElementById("opt-subtitles"),
  optSubsWrap: document.getElementById("opt-subs-wrap"),

  playlistPanel: document.getElementById("playlist-panel"),
  playlistCountLabel: document.getElementById("playlist-count-label"),
  selectAllPlBtn: document.getElementById("select-all-pl-btn"),
  selectNonePlBtn: document.getElementById("select-none-pl-btn"),
  playlistItems: document.getElementById("playlist-items"),
  closePreviewBtn: document.getElementById("close-preview-btn"),
  startDownloadBtn: document.getElementById("start-download-btn"),
  startDownloadLabel: document.getElementById("start-download-label"),

  queueSummary: document.getElementById("queue-summary"),
  viewAllTransfersBtn: document.getElementById("view-all-transfers-btn"),
  clearFinishedBtn: document.getElementById("clear-finished-btn"),
  queueEmpty: document.getElementById("queue-empty"),
  queueList: document.getElementById("queue-list"),

  filterTabs: Array.from(document.querySelectorAll(".filter-tab[data-filter-tab]")),
  transferSearch: document.getElementById("transfer-search"),
  libraryEmpty: document.getElementById("library-empty"),
  libraryList: document.getElementById("library-list"),

  settingsForm: document.getElementById("settings-form"),
  setDownloadDir: document.getElementById("set-download-dir"),
  setBrowseDirBtn: document.getElementById("set-browse-dir-btn"),
  setFilenameStyle: document.getElementById("set-filename-style"),
  setConcurrent: document.getElementById("set-concurrent"),
  setCookiesBrowser: document.getElementById("set-cookies-browser"),
  setSubsLang: document.getElementById("set-subs-lang"),
  setSpeedLimit: document.getElementById("set-speed-limit"),
  setPreferH264: document.getElementById("set-prefer-h264"),
  themeSystemLabel: document.getElementById("theme-system-label"),
  settingsYtdlpVersion: document.getElementById("settings-ytdlp-version"),
  updateYtdlpBtn: document.getElementById("update-ytdlp-btn"),

  dropOverlay: document.getElementById("drop-overlay"),

  playerDialog: document.getElementById("player-dialog"),
  playerTitle: document.getElementById("player-title"),
  playerSubtitle: document.getElementById("player-subtitle"),
  playerVideo: document.getElementById("player-video"),
  playerAudio: document.getElementById("player-audio"),
  closePlayerBtn: document.getElementById("close-player-btn"),
  playerFolderBtn: document.getElementById("player-folder-btn"),
  playerExternalBtn: document.getElementById("player-external-btn"),

  ytPlayerDialog: document.getElementById("yt-player-dialog"),
  ytPlayerTitle: document.getElementById("yt-player-title"),
  ytPlayerMeta: document.getElementById("yt-player-meta"),
  ytPlayerFrame: document.getElementById("yt-player-frame"),
  closeYtPlayerBtn: document.getElementById("close-yt-player-btn"),
  ytPlayerOpenLink: document.getElementById("yt-player-open-link"),
  ytPlayerFormatBtn: document.getElementById("yt-player-format-btn"),
  ytPlayerMp3Btn: document.getElementById("yt-player-mp3-btn"),
  ytPlayerMp4Btn: document.getElementById("yt-player-mp4-btn"),

  quitDialog: document.getElementById("quit-dialog"),
  quitMessage: document.getElementById("quit-message"),
  quitKeepBtn: document.getElementById("quit-keep-btn"),
  quitForceBtn: document.getElementById("quit-force-btn"),

  srStatus: document.getElementById("sr-status"),
  toastRegion: document.getElementById("toast-region"),
};

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `Request failed (${res.status})`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function cleanDisplayTitle(raw, fallback = "Untitled media") {
  const str = String(raw || "").trim();
  const visible = str.replace(/[\s\u2800\u200b-\u200f\u202a-\u202e\ufeff]+/g, "");
  return visible ? str : fallback;
}

function isValidHttpUrl(raw) {
  try {
    const u = new URL(raw.trim());
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}

function announce(message) {
  if (!message) return;
  if (typeof document.ariaNotify === "function") {
    try {
      document.ariaNotify(message);
      return;
    } catch {
      // Fallback below
    }
  }
  els.srStatus.textContent = "";
  window.setTimeout(() => {
    els.srStatus.textContent = message;
  }, 40);
}

function hasOpenModal() {
  return els.playerDialog.open || els.ytPlayerDialog.open || els.quitDialog.open;
}

function showToast(message, variant = "info") {
  announce(message);
  if (hasOpenModal()) return;

  const toast = document.createElement("div");
  toast.className = `toast-item is-${variant}`;

  const text = document.createElement("span");
  text.className = "toast-text";
  text.textContent = message;

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.textContent = "×";

  toast.append(text, closeBtn);
  els.toastRegion.appendChild(toast);

  if (typeof els.toastRegion.showPopover === "function") {
    try {
      if (!els.toastRegion.matches(":popover-open")) {
        els.toastRegion.showPopover();
      }
    } catch {
      // Ignore
    }
  }

  let timerId = null;
  const dismiss = () => {
    if (timerId) window.clearTimeout(timerId);
    const wasFocused = toast.contains(document.activeElement);
    toast.remove();
    const remaining = els.toastRegion.querySelectorAll(".toast-item");
    if (remaining.length === 0 && typeof els.toastRegion.hidePopover === "function") {
      try {
        if (els.toastRegion.matches(":popover-open")) {
          els.toastRegion.hidePopover();
        }
      } catch {
        // Ignore
      }
    } else if (wasFocused && remaining.length > 0) {
      remaining[0].querySelector(".toast-close")?.focus();
    }
  };

  closeBtn.addEventListener("click", dismiss);

  if (variant !== "error") {
    const scheduleClose = () => {
      timerId = window.setTimeout(() => {
        if (toast.contains(document.activeElement)) {
          scheduleClose();
          return;
        }
        dismiss();
      }, 4500);
    };
    scheduleClose();
  }
}

/* Theme management */
const darkMedia = window.matchMedia("(prefers-color-scheme: dark)");

function updateSystemThemeLabel() {
  const current = darkMedia.matches ? "dark" : "light";
  els.themeSystemLabel.textContent = `System (Currently ${current})`;
}

function getStoredTheme() {
  try {
    const val = localStorage.getItem("color-scheme");
    if (val === "light" || val === "dark") return val;
  } catch {
    // Ignore
  }
  return "system";
}

function applyThemeChoice(choice) {
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (choice === "light" || choice === "dark") {
    meta.content = choice;
    try {
      localStorage.setItem("color-scheme", choice);
    } catch {
      // Ignore
    }
  } else {
    meta.content = "light dark";
    try {
      localStorage.removeItem("color-scheme");
    } catch {
      // Ignore
    }
  }
  syncThemeRadios();
}

function syncThemeRadios() {
  const current = getStoredTheme();
  const radio = els.settingsForm.querySelector(`input[name="theme_choice"][value="${current}"]`);
  if (radio) radio.checked = true;
}

darkMedia.addEventListener("change", updateSystemThemeLabel);
window.addEventListener("storage", (e) => {
  if (e.key === "color-scheme") {
    const meta = document.querySelector('meta[name="color-scheme"]');
    meta.content = e.newValue === "light" || e.newValue === "dark" ? e.newValue : "light dark";
    syncThemeRadios();
  }
});

/* Sidebar Navigation & Views */
function switchView(viewName, filterName = null) {
  state.activeView = viewName;
  if (filterName) {
    state.transferFilter = filterName;
  }

  els.viewDownloader.hidden = viewName !== "downloader";
  els.viewSearch.hidden = viewName !== "search";
  els.viewTransfers.hidden = viewName !== "transfers";
  els.viewSettings.hidden = viewName !== "settings";

  els.composerModeSwitch.hidden = viewName !== "downloader";

  if (viewName === "downloader") {
    els.topbarTitle.textContent = "Downloader";
  } else if (viewName === "search") {
    els.topbarTitle.textContent = "Search YouTube";
  } else if (viewName === "transfers") {
    const labels = {
      all: "All transfers",
      active: "Active transfers",
      completed: "Completed transfers",
      failed: "Failed transfers",
    };
    els.topbarTitle.textContent = labels[state.transferFilter] || "Transfers";
  } else {
    els.topbarTitle.textContent = "Settings";
    updateSystemThemeLabel();
    syncThemeRadios();
  }

  for (const btn of els.navItems) {
    const navTarget = btn.dataset.nav;
    const navFilter = btn.dataset.filter || null;
    const isMatch =
      navTarget === viewName && (viewName !== "transfers" || navFilter === state.transferFilter);
    btn.classList.toggle("is-active", isMatch);
    if (isMatch) {
      btn.setAttribute("aria-current", "page");
    } else {
      btn.removeAttribute("aria-current");
    }
  }

  if (viewName === "transfers") {
    syncFilterTabs();
    renderTransfersLibrary();
  } else if (viewName === "search") {
    els.ytSearchInput.focus();
  }

  updateTopbarClearVisibility();
  closeMobileNav();
}

function syncFilterTabs() {
  for (const tab of els.filterTabs) {
    const active = tab.dataset.filterTab === state.transferFilter;
    tab.classList.toggle("is-active", active);
    tab.setAttribute("aria-selected", String(active));
  }
}

function closeMobileNav() {
  els.appShell.classList.remove("is-nav-open");
  els.mobileMenuBtn.setAttribute("aria-expanded", "false");
}

els.mobileMenuBtn.addEventListener("click", () => {
  const next = !els.appShell.classList.contains("is-nav-open");
  els.appShell.classList.toggle("is-nav-open", next);
  els.mobileMenuBtn.setAttribute("aria-expanded", String(next));
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && els.appShell.classList.contains("is-nav-open")) {
    closeMobileNav();
  }
});

document.addEventListener("click", (e) => {
  if (!els.appShell.classList.contains("is-nav-open")) return;
  const sidebar = els.appShell.querySelector(".sidebar");
  if (sidebar && !sidebar.contains(e.target) && !els.mobileMenuBtn.contains(e.target)) {
    closeMobileNav();
  }
});

for (const btn of els.navItems) {
  btn.addEventListener("click", () => {
    switchView(btn.dataset.nav, btn.dataset.filter || null);
  });
}

for (const tab of els.filterTabs) {
  tab.addEventListener("click", () => {
    switchView("transfers", tab.dataset.filterTab);
  });
}

els.viewAllTransfersBtn.addEventListener("click", () => switchView("transfers", "all"));

els.transferSearch.addEventListener("input", () => {
  state.searchQuery = els.transferSearch.value.trim().toLowerCase();
  renderTransfersLibrary();
});

/* Health & Settings */
async function loadHealth() {
  try {
    const health = await api("/api/health");
    els.engineStatus.classList.remove("is-error");
    els.engineStatus.classList.add("is-ready");
    els.engineStatusText.textContent = health.ffmpeg_available
      ? `Ready · v${health.yt_dlp_version}`
      : `FFmpeg missing · v${health.yt_dlp_version}`;
    els.settingsYtdlpVersion.textContent = `Installed version: ${health.yt_dlp_version}${
      health.ffmpeg_available ? " · FFmpeg connected" : " · FFmpeg not found on PATH"
    }`;
  } catch {
    els.engineStatus.classList.add("is-error");
    els.engineStatusText.textContent = "Server offline";
  }
}

async function loadSettings() {
  const settings = await api("/api/settings");
  applySettingsToUI(settings);
}

function formatShortFolder(fullPath) {
  const parts = String(fullPath || "").split(/[\\/]/).filter(Boolean);
  return parts.length > 2 ? parts.slice(-2).join("\\") : String(fullPath || "");
}

function applySettingsToUI(settings) {
  state.settings = settings;
  els.currentSaveDir.textContent = formatShortFolder(settings.download_dir);
  els.currentSaveDir.title = settings.download_dir;
  els.optMetadata.checked = Boolean(settings.embed_metadata);
  els.optThumbnail.checked = Boolean(settings.embed_thumbnail);

  els.setDownloadDir.value = settings.download_dir || "";
  els.setFilenameStyle.value = settings.filename_style || "clean";
  els.setConcurrent.value = String(settings.concurrent_downloads || 2);
  els.setCookiesBrowser.value = settings.cookies_browser || "none";
  els.setSubsLang.value = settings.subtitles_lang || "en";
  els.setSpeedLimit.value = String(settings.speed_limit_kbps ?? 0);
  els.setPreferH264.checked = Boolean(settings.prefer_h264);
}

/* Single vs Batch Mode */
function setInputMode(mode) {
  const isSingle = mode === "single";
  els.singleModeBtn.classList.toggle("is-active", isSingle);
  els.singleModeBtn.setAttribute("aria-pressed", String(isSingle));
  els.batchModeBtn.classList.toggle("is-active", !isSingle);
  els.batchModeBtn.setAttribute("aria-pressed", String(!isSingle));

  els.inspectForm.hidden = !isSingle;
  els.batchForm.hidden = isSingle;
  if (!isSingle) {
    state.inspectSeq += 1;
    els.fetchBtn.disabled = false;
    els.inspectLoading.hidden = true;
    els.previewSection.hidden = true;
    state.currentInspect = null;
    els.batchUrls.focus();
  } else {
    els.videoUrl.focus();
  }
}

els.singleModeBtn.addEventListener("click", () => setInputMode("single"));
els.batchModeBtn.addEventListener("click", () => setInputMode("batch"));

els.batchModeSelect.addEventListener("change", () => {
  const isAudio = els.batchModeSelect.value === "audio";
  els.batchQualityWrap.hidden = isAudio;
  els.batchAudioWrap.hidden = !isAudio;
});

/* URL Input Validation & Inspect */
function setUrlError(msg) {
  if (msg) {
    els.urlError.textContent = msg;
    els.urlError.hidden = false;
    els.videoUrl.setAttribute("aria-invalid", "true");
  } else {
    els.urlError.textContent = "";
    els.urlError.hidden = true;
    els.videoUrl.removeAttribute("aria-invalid");
  }
}

function updateClearButton() {
  els.clearUrlBtn.hidden = els.videoUrl.value.length === 0;
}

els.videoUrl.addEventListener("input", () => {
  updateClearButton();
  if (els.urlError.textContent && els.videoUrl.value.trim()) {
    setUrlError("");
  }
});

els.videoUrl.addEventListener("keydown", (e) => {
  if (e.isComposing) return;
  if (e.key === "Enter") {
    e.preventDefault();
    els.inspectForm.requestSubmit();
  }
});

els.videoUrl.addEventListener("paste", () => {
  const wasEmpty = els.videoUrl.value.trim() === "";
  window.setTimeout(() => {
    updateClearButton();
    if (wasEmpty && isValidHttpUrl(els.videoUrl.value)) {
      inspectUrl(els.videoUrl.value.trim(), false);
    }
  }, 10);
});

els.clearUrlBtn.addEventListener("click", () => {
  state.inspectSeq += 1;
  els.fetchBtn.disabled = false;
  els.inspectLoading.hidden = true;
  els.videoUrl.value = "";
  state.urlTouched = false;
  setUrlError("");
  updateClearButton();
  els.previewSection.hidden = true;
  state.currentInspect = null;
  els.videoUrl.focus();
});

els.closePreviewBtn.addEventListener("click", () => {
  state.inspectSeq += 1;
  els.fetchBtn.disabled = false;
  els.inspectLoading.hidden = true;
  els.previewSection.hidden = true;
  state.currentInspect = null;
});

async function readUrlFromInputOrClipboard() {
  const current = els.videoUrl.value.trim();
  if (isValidHttpUrl(current)) return current;
  try {
    const clip = (await navigator.clipboard.readText()).trim();
    if (isValidHttpUrl(clip)) {
      els.videoUrl.value = clip;
      updateClearButton();
      setUrlError("");
      return clip;
    }
  } catch {
    // Clipboard blocked
  }
  return null;
}

els.pasteBtn.addEventListener("click", async () => {
  try {
    const text = (await navigator.clipboard.readText()).trim();
    if (!text) {
      showToast("Clipboard is empty", "info");
      return;
    }
    els.videoUrl.value = text;
    updateClearButton();
    setUrlError("");
    if (isValidHttpUrl(text)) {
      await inspectUrl(text, false);
    } else {
      els.videoUrl.focus();
      setUrlError("Clipboard text doesn't look like a web link (https://...)");
    }
  } catch {
    showToast("Clipboard access blocked — press Ctrl+V inside the input", "info");
    els.videoUrl.focus();
  }
});

async function quickSavePreset(mode, quality, audioFormat = "mp3") {
  const url = await readUrlFromInputOrClipboard();
  if (!url) {
    setUrlError("Paste a valid video link first or copy one to your clipboard");
    els.videoUrl.focus();
    return;
  }
  setUrlError("");
  try {
    await api("/api/download", {
      method: "POST",
      body: JSON.stringify({
        items: [{ url }],
        mode,
        quality,
        audio_format: audioFormat,
        embed_thumbnail: state.settings?.embed_thumbnail ?? true,
        embed_metadata: state.settings?.embed_metadata ?? true,
        download_subtitles: false,
        output_dir: state.settings?.download_dir,
      }),
    });
    showToast("Added to transfer queue", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

els.quickMp4Btn.addEventListener("click", () => quickSavePreset("video_audio", "best"));
els.quick1080Btn.addEventListener("click", () => quickSavePreset("video_audio", "1080"));
els.quickMp3Btn.addEventListener("click", () => quickSavePreset("audio", "best", "mp3"));

els.inspectForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  state.urlTouched = true;
  const raw = els.videoUrl.value.trim();
  if (!raw) {
    setUrlError("Paste a video link or type keywords to search YouTube");
    els.videoUrl.focus();
    return;
  }
  setUrlError("");
  if (isValidHttpUrl(raw)) {
    await inspectUrl(raw, false);
    return;
  }
  if (/^([\w-]+\.)+[a-z]{2,}(\/|\?|#|$)/i.test(raw)) {
    const prefixed = `https://${raw}`;
    els.videoUrl.value = prefixed;
    await inspectUrl(prefixed, false);
    return;
  }
  // Treat plain text keywords as a YouTube search
  switchView("search");
  els.ytSearchInput.value = raw;
  await runYouTubeSearch(raw, 12);
});

async function inspectUrl(url, includePlaylist) {
  const seq = ++state.inspectSeq;
  els.fetchBtn.disabled = true;
  els.inspectLoading.hidden = false;
  els.inspectLoadingText.textContent = includePlaylist
    ? "Loading playlist entries"
    : "Reading stream metadata and resolutions";

  try {
    const info = await api("/api/inspect", {
      method: "POST",
      body: JSON.stringify({ url, include_playlist: includePlaylist }),
    });
    if (seq !== state.inspectSeq) return;
    state.currentInspect = info;
    renderPreview(info);
  } catch (err) {
    if (seq !== state.inspectSeq) return;
    setUrlError(err.message);
    els.previewSection.hidden = true;
    state.currentInspect = null;
  } finally {
    if (seq === state.inspectSeq) {
      els.fetchBtn.disabled = false;
      els.inspectLoading.hidden = true;
    }
  }
}

els.loadPlaylistBtn.addEventListener("click", () => {
  const url = els.videoUrl.value.trim();
  if (url) inspectUrl(url, true);
});

els.previewThumb.addEventListener("error", () => {
  if (!els.previewThumb.getAttribute("src")?.endsWith("/favicon.svg")) {
    els.previewThumb.src = "/favicon.svg";
  }
});

function renderPreview(info) {
  els.previewSection.hidden = false;
  els.previewThumb.src = info.thumbnail || "/favicon.svg";
  els.previewThumb.alt = info.title ? `Thumbnail for ${info.title}` : "Media thumbnail";

  if (info.is_playlist) {
    els.previewDuration.textContent = `${info.entry_count} videos`;
    els.previewDuration.hidden = false;
  } else if (info.duration_string) {
    els.previewDuration.textContent = info.duration_string;
    els.previewDuration.hidden = false;
  } else {
    els.previewDuration.hidden = true;
  }

  els.previewSite.textContent = info.extractor || "Media";
  els.loadPlaylistBtn.hidden = !info.has_playlist_param;
  els.previewHeading.textContent = cleanDisplayTitle(info.title, "Untitled media");
  els.previewUploader.textContent = info.uploader ? info.uploader : "";

  els.clipStart.value = "";
  els.clipEnd.value = "";
  els.clipRangeWrap.hidden = Boolean(info.is_playlist);

  // Build clickable quality tiles
  els.qualityTiles.replaceChildren();
  (info.qualities || []).forEach((q, idx) => {
    const label = document.createElement("label");
    label.className = "choice-tile";

    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "quality";
    radio.value = q.value;
    if (idx === 0) radio.checked = true;

    const titleSpan = document.createElement("span");
    titleSpan.className = "choice-title";
    titleSpan.textContent = q.value === "best" ? "Best" : `${q.value}p`;

    const subSpan = document.createElement("span");
    subSpan.className = "choice-sub";
    if (q.detail) {
      subSpan.textContent = q.detail;
    } else if (q.value === "2160") {
      subSpan.textContent = "4K UHD";
    } else if (q.value === "1440") {
      subSpan.textContent = "2K QHD";
    } else if (q.value === "1080") {
      subSpan.textContent = "Full HD";
    } else if (q.value === "720") {
      subSpan.textContent = "HD";
    } else {
      subSpan.textContent = "Standard";
    }

    label.append(radio, titleSpan, subSpan);
    els.qualityTiles.appendChild(label);
  });

  els.optSubsWrap.hidden = !info.has_subtitles;
  if (!info.has_subtitles) {
    els.optSubtitles.checked = false;
  }

  // Playlist panel
  if (info.is_playlist && Array.isArray(info.entries) && info.entries.length > 0) {
    els.playlistPanel.hidden = false;
    els.playlistItems.replaceChildren();
    for (const entry of info.entries) {
      const row = document.createElement("label");
      row.className = "playlist-row";

      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = true;
      cb.dataset.index = String(entry.index);
      cb.addEventListener("change", updatePlaylistSelectionLabel);

      const titleSpan = document.createElement("span");
      titleSpan.className = "playlist-row-title";
      titleSpan.textContent = `${entry.index}. ${cleanDisplayTitle(entry.title, `Video ${entry.index}`)}`;

      const durSpan = document.createElement("span");
      durSpan.className = "playlist-row-dur";
      durSpan.textContent = entry.duration_string || "";

      row.append(cb, titleSpan, durSpan);
      els.playlistItems.appendChild(row);
    }
    updatePlaylistSelectionLabel();
  } else {
    els.playlistPanel.hidden = true;
    els.playlistItems.replaceChildren();
    els.startDownloadLabel.textContent = "Download";
    els.startDownloadBtn.disabled = false;
  }

  updateFormatModeVisibility();
}

function updatePlaylistSelectionLabel() {
  const boxes = els.playlistItems.querySelectorAll('input[type="checkbox"]');
  const checked = Array.from(boxes).filter((b) => b.checked).length;
  els.playlistCountLabel.textContent = `${checked} of ${boxes.length} selected`;
  els.startDownloadLabel.textContent =
    checked > 0 ? `Download ${checked} video${checked === 1 ? "" : "s"}` : "Select videos";
  els.startDownloadBtn.disabled = checked === 0;
}

els.selectAllPlBtn.addEventListener("click", () => {
  els.playlistItems.querySelectorAll('input[type="checkbox"]').forEach((b) => {
    b.checked = true;
  });
  updatePlaylistSelectionLabel();
});

els.selectNonePlBtn.addEventListener("click", () => {
  els.playlistItems.querySelectorAll('input[type="checkbox"]').forEach((b) => {
    b.checked = false;
  });
  updatePlaylistSelectionLabel();
});

function getSelectedDownloadMode() {
  const checked = els.downloadOptionsForm.querySelector('input[name="dl_mode"]:checked');
  return checked ? checked.value : "video_audio";
}

function getSelectedQuality() {
  const checked = els.downloadOptionsForm.querySelector('input[name="quality"]:checked');
  return checked ? checked.value : "best";
}

function getSelectedAudioFormat() {
  const checked = els.downloadOptionsForm.querySelector('input[name="audio_format"]:checked');
  return checked ? checked.value : "mp3";
}

function updateFormatModeVisibility() {
  const mode = getSelectedDownloadMode();
  els.qualityPickerWrap.hidden = mode === "audio";
  els.audioPickerWrap.hidden = mode !== "audio";
  els.optThumbnail.disabled = mode === "video_only";
}

els.downloadOptionsForm.querySelectorAll('input[name="dl_mode"]').forEach((radio) => {
  radio.addEventListener("change", updateFormatModeVisibility);
});

els.downloadOptionsForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!state.currentInspect) return;

  const mode = getSelectedDownloadMode();
  const info = state.currentInspect;
  let items = [];

  if (info.is_playlist && Array.isArray(info.entries)) {
    const selectedIndices = new Set(
      Array.from(els.playlistItems.querySelectorAll('input[type="checkbox"]:checked')).map((b) =>
        Number(b.dataset.index)
      )
    );
    items = info.entries
      .filter((entry) => selectedIndices.has(entry.index) && entry.url)
      .map((entry) => ({
        url: entry.url,
        title: entry.title,
        thumbnail: entry.thumbnail || info.thumbnail,
        uploader: entry.uploader || info.uploader,
        duration_string: entry.duration_string || "",
      }));
  } else {
    items = [
      {
        url: info.webpage_url || els.videoUrl.value.trim(),
        title: info.title,
        thumbnail: info.thumbnail,
        uploader: info.uploader,
        duration_string: info.duration_string || "",
      },
    ];
  }

  if (items.length === 0) {
    showToast("No downloadable items selected", "error");
    return;
  }

  els.startDownloadBtn.disabled = true;
  try {
    const res = await api("/api/download", {
      method: "POST",
      body: JSON.stringify({
        items,
        mode,
        quality: getSelectedQuality(),
        audio_format: getSelectedAudioFormat(),
        embed_thumbnail: els.optThumbnail.checked,
        embed_metadata: els.optMetadata.checked,
        download_subtitles: els.optSubtitles.checked,
        clip_start: info.is_playlist ? "" : els.clipStart.value.trim(),
        clip_end: info.is_playlist ? "" : els.clipEnd.value.trim(),
        output_dir: state.settings?.download_dir,
      }),
    });
    showToast(
      `Added ${res.jobs.length} download${res.jobs.length === 1 ? "" : "s"} to queue`,
      "success"
    );
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    if (state.currentInspect?.is_playlist && !els.playlistPanel.hidden) {
      updatePlaylistSelectionLabel();
    } else {
      els.startDownloadBtn.disabled = false;
    }
  }
});

/* Batch Submit */
els.batchForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const lines = els.batchUrls.value
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  const valid = lines.filter(isValidHttpUrl);
  const skipped = lines.length - valid.length;
  if (valid.length === 0) {
    els.batchError.textContent = "Paste at least one valid link starting with https:// or http://";
    els.batchError.hidden = false;
    els.batchUrls.setAttribute("aria-invalid", "true");
    els.batchUrls.focus();
    return;
  }

  els.batchError.hidden = true;
  els.batchUrls.removeAttribute("aria-invalid");
  els.batchDownloadBtn.disabled = true;

  try {
    const res = await api("/api/download", {
      method: "POST",
      body: JSON.stringify({
        items: valid.map((url) => ({ url })),
        mode: els.batchModeSelect.value,
        quality: els.batchQualitySelect.value,
        audio_format: els.batchAudioSelect.value,
        embed_thumbnail: state.settings?.embed_thumbnail ?? true,
        embed_metadata: state.settings?.embed_metadata ?? true,
        download_subtitles: false,
        output_dir: state.settings?.download_dir,
      }),
    });
    els.batchUrls.value = "";
    const skipNote = skipped > 0 ? ` (${skipped} invalid link${skipped === 1 ? "" : "s"} skipped)` : "";
    showToast(`Queued ${res.jobs.length} download${res.jobs.length === 1 ? "" : "s"}${skipNote}`, "success");
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    els.batchDownloadBtn.disabled = false;
  }
});

/* Drag & Drop Anywhere */
function extractDroppedUrl(dataTransfer) {
  const uri = dataTransfer.getData("text/uri-list") || "";
  const plain = dataTransfer.getData("text/plain") || "";
  const candidate = (uri.split(/\r?\n/).find((l) => l && !l.startsWith("#")) || plain).trim();
  return isValidHttpUrl(candidate) ? candidate : null;
}

window.addEventListener("dragenter", (e) => {
  if (e.dataTransfer?.types?.includes("text/uri-list") || e.dataTransfer?.types?.includes("text/plain")) {
    e.preventDefault();
    state.dragDepth += 1;
    els.dropOverlay.hidden = false;
  }
});

window.addEventListener("dragover", (e) => {
  if (!els.dropOverlay.hidden) {
    e.preventDefault();
  }
});

window.addEventListener("dragleave", () => {
  if (state.dragDepth > 0) {
    state.dragDepth -= 1;
    if (state.dragDepth === 0) {
      els.dropOverlay.hidden = true;
    }
  }
});

window.addEventListener("drop", (e) => {
  state.dragDepth = 0;
  els.dropOverlay.hidden = true;
  const dropped = e.dataTransfer ? extractDroppedUrl(e.dataTransfer) : null;
  if (!dropped) return;
  e.preventDefault();
  switchView("downloader");
  setInputMode("single");
  els.videoUrl.value = dropped;
  updateClearButton();
  setUrlError("");
  inspectUrl(dropped, false);
});

/* Folder Actions */
async function pickFolder() {
  try {
    const res = await api("/api/pick-folder", { method: "POST", body: "{}" });
    if (!res.cancelled && res.path) {
      if (state.settings) state.settings.download_dir = res.path;
      els.currentSaveDir.textContent = formatShortFolder(res.path);
      els.currentSaveDir.title = res.path;
      els.setDownloadDir.value = res.path;
      showToast("Download folder updated", "success");
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

els.changeFolderBtn.addEventListener("click", pickFolder);
els.setBrowseDirBtn.addEventListener("click", pickFolder);

els.openFolderSidebarBtn.addEventListener("click", async () => {
  try {
    await api("/api/open-folder", {
      method: "POST",
      body: JSON.stringify({ path: state.settings?.download_dir || "" }),
    });
  } catch (err) {
    showToast(err.message, "error");
  }
});

/* Queue & Library Rendering */
async function loadJobs() {
  const data = await api("/api/jobs");
  state.jobs = data.jobs || [];
  renderAllViews();
}

function updateTopbarClearVisibility() {
  const finished = state.jobs.filter((j) =>
    ["completed", "error", "cancelled"].includes(j.status)
  ).length;
  els.clearFinishedBtn.hidden = finished === 0;
  els.topbarClearBtn.hidden = state.activeView !== "transfers" || finished === 0;
}

function updateCounts() {
  const total = state.jobs.length;
  const active = state.jobs.filter((j) =>
    ["queued", "downloading", "processing"].includes(j.status)
  ).length;
  const completed = state.jobs.filter((j) => j.status === "completed").length;

  els.navCountAll.textContent = String(total);
  els.navCountCompleted.textContent = String(completed);
  els.navCountActive.textContent = String(active);
  els.navCountActive.hidden = active === 0;

  els.queueSummary.textContent = active > 0 ? `${active} active · ${total}` : String(total);
  els.viewAllTransfersBtn.hidden = total <= 6;

  updateTopbarClearVisibility();
}

function renderAllViews() {
  renderRecentTransfers();
  if (state.activeView === "transfers") {
    renderTransfersLibrary();
  }
  updateCounts();
}

function renderRecentTransfers() {
  const subset = state.jobs.slice(0, 6);
  els.queueEmpty.hidden = subset.length > 0;
  els.queueList.hidden = subset.length === 0;
  els.queueList.replaceChildren(...subset.map(createJobElement));
}

function getFilteredJobs() {
  return state.jobs.filter((job) => {
    if (state.transferFilter === "active") {
      if (!["queued", "downloading", "processing"].includes(job.status)) return false;
    } else if (state.transferFilter === "completed") {
      if (job.status !== "completed") return false;
    } else if (state.transferFilter === "failed") {
      if (!["error", "cancelled"].includes(job.status)) return false;
    }

    if (state.searchQuery) {
      const hay = `${job.title || ""} ${job.format_label || ""} ${job.uploader || ""}`.toLowerCase();
      if (!hay.includes(state.searchQuery)) return false;
    }
    return true;
  });
}

function renderTransfersLibrary() {
  const filtered = getFilteredJobs();
  els.libraryEmpty.hidden = filtered.length > 0;
  els.libraryList.hidden = filtered.length === 0;
  els.libraryList.replaceChildren(...filtered.map(createJobElement));
}

function createJobElement(job) {
  const li = document.createElement("li");
  li.className = "job-card";
  li.dataset.jobId = job.id;

  const img = document.createElement("img");
  img.className = "job-thumb";
  img.alt = "";
  img.src = job.thumbnail || "/favicon.svg";
  img.addEventListener("error", () => {
    const failed = img.getAttribute("src") || "";
    if (!failed.endsWith("/favicon.svg")) {
      img.dataset.failedSrc = failed;
      img.src = "/favicon.svg";
    }
  });

  const main = document.createElement("div");
  main.className = "job-main";

  const titleRow = document.createElement("div");
  titleRow.className = "job-title-row";

  const title = document.createElement("h3");
  title.className = "job-title";

  const tag = document.createElement("span");
  tag.className = "job-tag";

  titleRow.append(title, tag);

  const metaRow = document.createElement("div");
  metaRow.className = "job-meta-row";

  const statusSpan = document.createElement("span");
  statusSpan.className = "job-status-text";

  const speedSpan = document.createElement("span");
  speedSpan.className = "job-speed-text";

  const sizeSpan = document.createElement("span");
  sizeSpan.className = "job-size-text";

  metaRow.append(statusSpan, speedSpan, sizeSpan);

  const progressWrap = document.createElement("div");
  progressWrap.className = "job-progress-wrap";
  const progress = document.createElement("progress");
  progress.max = 100;
  progressWrap.appendChild(progress);

  const errorBox = document.createElement("div");
  errorBox.className = "job-error-box";
  errorBox.hidden = true;

  const errMsg = document.createElement("div");
  errMsg.className = "job-error-msg";

  const errDetails = document.createElement("details");
  const errSummary = document.createElement("summary");
  errSummary.textContent = "Technical details";
  const errPre = document.createElement("pre");
  errDetails.append(errSummary, errPre);
  errorBox.append(errMsg, errDetails);

  main.append(titleRow, metaRow, progressWrap, errorBox);

  const actions = document.createElement("div");
  actions.className = "job-actions";

  li.append(img, main, actions);
  patchJobElement(li, job);
  return li;
}

function patchJobElement(li, job) {
  const displayTitle = cleanDisplayTitle(job.title, cleanDisplayTitle(job.url, "Untitled media"));
  const thumb = li.querySelector(".job-thumb");
  const nextThumb = job.thumbnail || "/favicon.svg";
  if (thumb.dataset.failedSrc !== nextThumb && thumb.getAttribute("src") !== nextThumb) {
    thumb.dataset.failedSrc = "";
    thumb.src = nextThumb;
  }

  li.querySelector(".job-title").textContent = displayTitle;

  const tag = li.querySelector(".job-tag");
  tag.textContent = job.format_label || "Media";
  tag.classList.toggle("is-completed", job.status === "completed");
  tag.classList.toggle("is-error", job.status === "error");

  li.querySelector(".job-status-text").textContent = job.status_text || job.status;
  li.querySelector(".job-speed-text").textContent = [
    job.speed_text,
    job.eta_text ? `ETA ${job.eta_text}` : "",
  ]
    .filter(Boolean)
    .join(" · ");
  li.querySelector(".job-size-text").textContent = job.size_text || "";

  const progressWrap = li.querySelector(".job-progress-wrap");
  const progress = progressWrap.querySelector("progress");
  progress.setAttribute("aria-label", `Progress for ${displayTitle}`);
  progress.classList.toggle("is-done", job.status === "completed");

  if (job.status === "completed") {
    progressWrap.hidden = false;
    progress.value = 100;
  } else if (job.status === "error" || job.status === "cancelled") {
    progressWrap.hidden = true;
  } else if (job.status === "processing" || (job.status === "downloading" && !job.progress)) {
    progressWrap.hidden = false;
    progress.removeAttribute("value");
  } else {
    progressWrap.hidden = false;
    progress.value = Number(job.progress || 0);
  }

  const errorBox = li.querySelector(".job-error-box");
  if (job.status === "error" && job.error) {
    errorBox.hidden = false;
    errorBox.querySelector(".job-error-msg").textContent = job.error;
    const details = errorBox.querySelector("details");
    if (job.raw_error) {
      details.hidden = false;
      details.querySelector("pre").textContent = job.raw_error;
    } else {
      details.hidden = true;
    }
  } else {
    errorBox.hidden = true;
  }

  const actions = li.querySelector(".job-actions");
  const currentStateKey = `${job.status}:${Boolean(job.filepath)}`;
  if (actions.dataset.stateKey !== currentStateKey) {
    actions.dataset.stateKey = currentStateKey;
    actions.replaceChildren();

    if (["queued", "downloading", "processing"].includes(job.status)) {
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-secondary btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", () => cancelJob(job.id));
      actions.appendChild(cancelBtn);
    } else {
      if (job.status === "completed" && job.filepath) {
        const jobId = job.id;
        const previewBtn = document.createElement("button");
        previewBtn.type = "button";
        previewBtn.className = "btn btn-secondary btn-sm";
        previewBtn.textContent = "Play";
        previewBtn.setAttribute("aria-label", `Preview ${displayTitle}`);
        previewBtn.addEventListener("click", () => {
          const latest = state.jobs.find((j) => j.id === jobId) || job;
          openInlinePlayer(latest);
        });

        const showBtn = document.createElement("button");
        showBtn.type = "button";
        showBtn.className = "btn btn-secondary btn-sm";
        showBtn.textContent = "Folder";
        showBtn.setAttribute("aria-label", `Show ${displayTitle} in folder`);
        showBtn.addEventListener("click", () => {
          const latest = state.jobs.find((j) => j.id === jobId) || job;
          openFolder(latest.filepath);
        });

        actions.append(previewBtn, showBtn);
      }

      if (job.status === "error" || job.status === "cancelled") {
        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.className = "btn btn-secondary btn-sm";
        retryBtn.textContent = "Retry";
        retryBtn.addEventListener("click", () => retryJob(job.id));
        actions.appendChild(retryBtn);
      }

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn-ghost btn-sm";
      removeBtn.setAttribute("aria-label", `Remove ${displayTitle} from list`);
      removeBtn.textContent = "Remove";
      removeBtn.addEventListener("click", () => removeJob(job.id));
      actions.appendChild(removeBtn);
    }
  }
}

function upsertJob(job, announceTerminal = false) {
  const idx = state.jobs.findIndex((j) => j.id === job.id);
  const prevStatus = idx >= 0 ? state.jobs[idx].status : null;
  const prevSeq = idx >= 0 ? Number(state.jobs[idx].seq || 0) : -1;
  const nextSeq = Number(job.seq || 0);
  if (idx >= 0 && nextSeq < prevSeq) {
    return;
  }
  const isNew = idx < 0;
  if (idx >= 0) {
    state.jobs[idx] = job;
  } else {
    state.jobs.unshift(job);
  }

  // Update matching cards in place if present, otherwise re-render view slices
  if (isNew) {
    renderAllViews();
  } else {
    let patched = false;
    document.querySelectorAll(`[data-job-id="${job.id}"]`).forEach((li) => {
      patchJobElement(li, job);
      patched = true;
    });
    if (!patched) {
      renderAllViews();
    } else {
      updateCounts();
    }
  }

  if (announceTerminal && prevStatus !== job.status) {
    const title = cleanDisplayTitle(job.title, "download");
    if (job.status === "completed") {
      showToast(`Finished: ${title}`, "success");
    } else if (job.status === "error") {
      showToast(`Failed: ${title}`, "error");
    }
  }
}

/* Inline Media Player Modal */
function openInlinePlayer(job) {
  state.playerJob = job;
  const title = cleanDisplayTitle(job.title, "Media preview");
  els.playerTitle.textContent = title;
  els.playerSubtitle.textContent = [job.format_label, job.size_text].filter(Boolean).join(" · ");

  const src = `/api/media/${job.id}`;
  const isAudio = job.mode === "audio" || /\.(mp3|m4a|flac|wav|ogg|opus)$/i.test(job.filepath || "");

  els.playerVideo.pause();
  els.playerAudio.pause();
  els.playerVideo.removeAttribute("src");
  els.playerAudio.removeAttribute("src");

  if (isAudio) {
    els.playerVideo.hidden = true;
    els.playerAudio.hidden = false;
    els.playerAudio.src = src;
  } else {
    els.playerAudio.hidden = true;
    els.playerVideo.hidden = false;
    els.playerVideo.src = src;
  }

  els.playerDialog.showModal();
}

function stopInlinePlayer() {
  els.playerVideo.pause();
  els.playerAudio.pause();
  els.playerVideo.removeAttribute("src");
  els.playerAudio.removeAttribute("src");
  els.playerVideo.load();
  els.playerAudio.load();
  state.playerJob = null;
}

els.closePlayerBtn.addEventListener("click", () => {
  els.playerDialog.close();
});

els.playerDialog.addEventListener("close", stopInlinePlayer);

els.playerFolderBtn.addEventListener("click", () => {
  if (state.playerJob?.filepath) openFolder(state.playerJob.filepath);
});

els.playerExternalBtn.addEventListener("click", () => {
  if (state.playerJob?.id) openFile(state.playerJob.id);
});

/* Job Actions */
async function cancelJob(id) {
  try {
    const res = await api(`/api/jobs/${id}/cancel`, { method: "POST", body: "{}" });
    if (res.job) upsertJob(res.job, false);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function retryJob(id) {
  try {
    const res = await api(`/api/jobs/${id}/retry`, { method: "POST", body: "{}" });
    if (res.job) upsertJob(res.job, false);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function removeJob(id) {
  try {
    await api(`/api/jobs/${id}/remove`, { method: "POST", body: "{}" });
    state.jobs = state.jobs.filter((j) => j.id !== id);
    renderAllViews();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function openFile(jobId) {
  try {
    await api("/api/open-file", {
      method: "POST",
      body: JSON.stringify({ job_id: jobId }),
    });
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function openFolder(path) {
  try {
    await api("/api/open-folder", {
      method: "POST",
      body: JSON.stringify({ path }),
    });
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function clearFinishedJobs() {
  try {
    await api("/api/jobs/clear", { method: "POST", body: "{}" });
    state.jobs = state.jobs.filter((j) =>
      ["queued", "downloading", "processing"].includes(j.status)
    );
    renderAllViews();
  } catch (err) {
    showToast(err.message, "error");
  }
}

els.clearFinishedBtn.addEventListener("click", clearFinishedJobs);
els.topbarClearBtn.addEventListener("click", clearFinishedJobs);

/* Settings Form */
els.settingsForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const themeChoice =
    els.settingsForm.querySelector('input[name="theme_choice"]:checked')?.value || "system";
  applyThemeChoice(themeChoice);

  try {
    const updated = await api("/api/settings", {
      method: "POST",
      body: JSON.stringify({
        download_dir: els.setDownloadDir.value.trim(),
        filename_style: els.setFilenameStyle.value,
        concurrent_downloads: Number(els.setConcurrent.value),
        cookies_browser: els.setCookiesBrowser.value,
        subtitles_lang: els.setSubsLang.value.trim(),
        speed_limit_kbps: Number(els.setSpeedLimit.value || 0),
        prefer_h264: els.setPreferH264.checked,
      }),
    });
    applySettingsToUI(updated);
    showToast("Settings saved", "success");
  } catch (err) {
    showToast(err.message, "error");
  }
});

els.updateYtdlpBtn.addEventListener("click", async () => {
  els.updateYtdlpBtn.disabled = true;
  els.updateYtdlpBtn.textContent = "Updating…";
  try {
    const res = await api("/api/update-ytdlp", { method: "POST", body: "{}" });
    els.settingsYtdlpVersion.textContent = res.message || "Updated successfully";
  } catch (err) {
    els.settingsYtdlpVersion.textContent = `Update failed: ${err.message}`;
  } finally {
    els.updateYtdlpBtn.disabled = false;
    els.updateYtdlpBtn.textContent = "Check for updates";
  }
});

/* YouTube Search */
function setSearchError(msg) {
  if (msg) {
    els.ytSearchError.textContent = msg;
    els.ytSearchError.hidden = false;
    els.ytSearchInput.setAttribute("aria-invalid", "true");
  } else {
    els.ytSearchError.textContent = "";
    els.ytSearchError.hidden = true;
    els.ytSearchInput.removeAttribute("aria-invalid");
  }
}

async function runYouTubeSearch(query, limit = 12, { append = false } = {}) {
  const clean = query.trim();
  if (!clean) {
    setSearchError("Enter keywords to search YouTube");
    els.ytSearchInput.focus();
    return;
  }
  if (append && (state.ytLoadingMore || !state.ytHasMore)) return;

  const seq = ++state.ytSearchSeq;
  setSearchError("");
  state.ytQuery = clean;
  state.ytLimit = limit;

  if (append) {
    state.ytLoadingMore = true;
    els.ytMoreLoading.hidden = false;
    els.ytEndNote.hidden = true;
  } else {
    state.ytLoadingMore = false;
    state.ytSeenIds.clear();
    state.ytResults = [];
    state.ytHasMore = false;
    els.ytSearchBtn.disabled = true;
    els.ytSearchLoading.hidden = false;
    els.ytMoreLoading.hidden = true;
    els.ytEndNote.hidden = true;
  }

  let succeeded = false;
  try {
    const data = await api("/api/search", {
      method: "POST",
      body: JSON.stringify({ query: clean, limit }),
    });
    if (seq !== state.ytSearchSeq) return;
    succeeded = true;
    const fetched = data.results || [];
    const newlyAdded = [];
    for (const item of fetched) {
      const key = item.id || item.url;
      if (!state.ytSeenIds.has(key)) {
        state.ytSeenIds.add(key);
        state.ytResults.push(item);
        newlyAdded.push(item);
      }
    }

    state.ytHasMore = limit < 96 && newlyAdded.length > 0 && fetched.length >= Math.min(limit, 10);

    if (append) {
      appendSearchCards(newlyAdded);
    } else {
      renderSearchResults();
    }
  } catch (err) {
    if (seq !== state.ytSearchSeq) return;
    if (!append) {
      setSearchError(err.message);
    } else {
      showToast(err.message, "error");
      state.ytHasMore = false;
    }
  } finally {
    if (seq !== state.ytSearchSeq) return;
    if (append) {
      state.ytLoadingMore = false;
      els.ytMoreLoading.hidden = true;
      els.ytEndNote.hidden = !succeeded || state.ytHasMore || state.ytResults.length === 0;
    } else {
      els.ytSearchBtn.disabled = false;
      els.ytSearchLoading.hidden = true;
      els.ytEndNote.hidden = !succeeded || state.ytHasMore || state.ytResults.length === 0;
    }
  }
}

function createSearchCardElement(item) {
  const li = document.createElement("li");
  li.className = "yt-card";

  const thumbWrap = document.createElement("div");
  thumbWrap.className = "yt-thumb-wrap";

  const thumbBtn = document.createElement("button");
  thumbBtn.type = "button";
  thumbBtn.className = "yt-thumb-btn";
  thumbBtn.setAttribute("aria-label", `Play ${item.title}`);
  thumbBtn.addEventListener("click", () => openYouTubePlayer(item));

  const img = document.createElement("img");
  img.className = "yt-thumb";
  img.loading = "lazy";
  img.src = item.thumbnail || "/favicon.svg";
  img.alt = "";

  const playBadge = document.createElement("span");
  playBadge.className = "yt-play-badge";
  playBadge.setAttribute("aria-hidden", "true");
  const playSvg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  playSvg.setAttribute("viewBox", "0 0 24 24");
  playSvg.setAttribute("width", "18");
  playSvg.setAttribute("height", "18");
  playSvg.setAttribute("fill", "currentColor");
  const playPath = document.createElementNS("http://www.w3.org/2000/svg", "path");
  playPath.setAttribute("d", "M8 5.5v13l10-6.5z");
  playSvg.appendChild(playPath);
  playBadge.appendChild(playSvg);

  thumbBtn.append(img, playBadge);
  thumbWrap.appendChild(thumbBtn);

  if (item.duration_string) {
    const dur = document.createElement("span");
    dur.className = item.is_live ? "timecode-badge yt-live-badge" : "timecode-badge";
    dur.textContent = item.duration_string;
    thumbWrap.appendChild(dur);
  }

  const body = document.createElement("div");
  body.className = "yt-card-body";

  const title = document.createElement("h2");
  title.className = "yt-title";
  title.textContent = item.title;

  const meta = document.createElement("p");
  meta.className = "yt-meta";
  meta.textContent = [item.channel, item.view_count_text].filter(Boolean).join(" · ");

  const actions = document.createElement("div");
  actions.className = "yt-actions";

  const selectBtn = document.createElement("button");
  selectBtn.type = "button";
  selectBtn.className = "btn btn-secondary btn-sm";
  selectBtn.textContent = "Choose format";
  selectBtn.addEventListener("click", () => {
    switchView("downloader");
    setInputMode("single");
    els.videoUrl.value = item.url;
    updateClearButton();
    setUrlError("");
    inspectUrl(item.url, false);
  });

  const mp4Btn = document.createElement("button");
  mp4Btn.type = "button";
  mp4Btn.className = "btn btn-primary btn-sm";
  mp4Btn.textContent = "MP4";
  mp4Btn.setAttribute("aria-label", `Download ${item.title} as MP4`);
  mp4Btn.addEventListener("click", () => queueSearchResult(item, "video_audio", "best"));

  const mp3Btn = document.createElement("button");
  mp3Btn.type = "button";
  mp3Btn.className = "btn btn-secondary btn-sm";
  mp3Btn.textContent = "MP3";
  mp3Btn.setAttribute("aria-label", `Download ${item.title} as MP3`);
  mp3Btn.addEventListener("click", () => queueSearchResult(item, "audio", "best", "mp3"));

  actions.append(selectBtn, mp4Btn, mp3Btn);
  body.append(title, meta, actions);
  li.append(thumbWrap, body);
  return li;
}

function renderSearchResults() {
  const results = state.ytResults;
  if (results.length === 0) {
    els.ytResultsWrap.hidden = true;
    els.ytSearchEmpty.hidden = false;
    els.ytSearchEmpty.querySelector(".empty-title").textContent = "No videos found";
    els.ytSearchEmpty.querySelector(".empty-desc").textContent =
      "Try a different search term or paste a direct link in Downloader";
    return;
  }

  els.ytSearchEmpty.hidden = true;
  els.ytResultsWrap.hidden = false;
  els.ytResultsMeta.textContent = `${results.length} results for "${state.ytQuery}"`;
  els.ytResultsGrid.replaceChildren(...results.map(createSearchCardElement));
}

function appendSearchCards(newItems) {
  if (newItems.length === 0) return;
  els.ytResultsMeta.textContent = `${state.ytResults.length} results for "${state.ytQuery}"`;
  for (const item of newItems) {
    els.ytResultsGrid.appendChild(createSearchCardElement(item));
  }
}

async function queueSearchResult(item, mode, quality, audioFormat = "mp3") {
  try {
    await api("/api/download", {
      method: "POST",
      body: JSON.stringify({
        items: [
          {
            url: item.url,
            title: item.title,
            thumbnail: item.thumbnail,
            uploader: item.channel,
            duration_string: item.duration_string,
          },
        ],
        mode,
        quality,
        audio_format: audioFormat,
        embed_thumbnail: state.settings?.embed_thumbnail ?? true,
        embed_metadata: state.settings?.embed_metadata ?? true,
        download_subtitles: false,
        output_dir: state.settings?.download_dir,
      }),
    });
    showToast(`Queued: ${item.title}`, "success");
  } catch (err) {
    showToast(err.message, "error");
  }
}

els.ytSearchInput.addEventListener("input", () => {
  if (els.ytSearchError.textContent && els.ytSearchInput.value.trim()) {
    setSearchError("");
  }
});

els.ytSearchInput.addEventListener("keydown", (e) => {
  if (e.isComposing) return;
  if (e.key === "Enter") {
    e.preventDefault();
    els.ytSearchForm.requestSubmit();
  }
});

els.ytSearchForm.addEventListener("submit", (e) => {
  e.preventDefault();
  runYouTubeSearch(els.ytSearchInput.value, 12);
});

const searchSentinelObserver = new IntersectionObserver(
  (entries) => {
    if (
      entries.some((entry) => entry.isIntersecting) &&
      !els.viewSearch.hidden &&
      state.ytQuery &&
      state.ytHasMore &&
      !state.ytLoadingMore &&
      !els.ytSearchBtn.disabled
    ) {
      const nextLimit = Math.min(96, state.ytLimit + 12);
      runYouTubeSearch(state.ytQuery, nextLimit, { append: true });
    }
  },
  { rootMargin: "220px 0px" }
);

searchSentinelObserver.observe(els.ytScrollSentinel);

/* Dialog Light-Dismiss Fallback (for browsers without closedby attribute support) */
function enableLightDismissFallback(dialog) {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    const isDialogContent =
      rect.top <= event.clientY &&
      event.clientY <= rect.top + rect.height &&
      rect.left <= event.clientX &&
      event.clientX <= rect.left + rect.width;
    if (!isDialogContent) {
      dialog.close();
    }
  });
}

enableLightDismissFallback(els.playerDialog);
enableLightDismissFallback(els.ytPlayerDialog);

/* YouTube Preview Player Modal */
function extractYouTubeId(item) {
  if (item.id && /^[a-zA-Z0-9_-]{11}$/.test(item.id)) return item.id;
  try {
    const u = new URL(item.url);
    const v = u.searchParams.get("v");
    if (v && /^[a-zA-Z0-9_-]{11}$/.test(v)) return v;
    if (u.hostname === "youtu.be") {
      const slug = u.pathname.split("/").filter(Boolean)[0] || "";
      if (/^[a-zA-Z0-9_-]{11}$/.test(slug)) return slug;
    }
    const m = u.pathname.match(/^\/(?:shorts|embed|live)\/([a-zA-Z0-9_-]{11})/);
    if (m) return m[1];
    return "";
  } catch {
    return "";
  }
}

function openYouTubePlayer(item) {
  const safeUrl = isValidHttpUrl(item.url) ? item.url : "";
  const videoId = extractYouTubeId(item);
  if (!videoId) {
    if (safeUrl) {
      window.open(safeUrl, "_blank", "noopener,noreferrer");
    }
    return;
  }
  state.ytPlayerItem = item;
  els.ytPlayerTitle.textContent = item.title;
  els.ytPlayerMeta.textContent = [item.channel, item.duration_string, item.view_count_text]
    .filter(Boolean)
    .join(" · ");
  els.ytPlayerOpenLink.href = safeUrl || `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`;
  els.ytPlayerFrame.src = `https://www.youtube.com/embed/${encodeURIComponent(videoId)}?autoplay=1&rel=0`;
  els.ytPlayerDialog.showModal();
}

function stopYouTubePlayer() {
  els.ytPlayerFrame.src = "about:blank";
  state.ytPlayerItem = null;
}

els.closeYtPlayerBtn.addEventListener("click", () => els.ytPlayerDialog.close());
els.ytPlayerDialog.addEventListener("close", stopYouTubePlayer);

els.ytPlayerFormatBtn.addEventListener("click", () => {
  const item = state.ytPlayerItem;
  els.ytPlayerDialog.close();
  if (!item) return;
  switchView("downloader");
  setInputMode("single");
  els.videoUrl.value = item.url;
  updateClearButton();
  setUrlError("");
  inspectUrl(item.url, false);
});

els.ytPlayerMp4Btn.addEventListener("click", () => {
  const item = state.ytPlayerItem;
  if (!item) return;
  els.ytPlayerDialog.close();
  queueSearchResult(item, "video_audio", "best");
});

els.ytPlayerMp3Btn.addEventListener("click", () => {
  const item = state.ytPlayerItem;
  if (!item) return;
  els.ytPlayerDialog.close();
  queueSearchResult(item, "audio", "best", "mp3");
});

/* Quit App */
async function shutdownServer(force = false) {
  try {
    await api("/api/shutdown", {
      method: "POST",
      body: JSON.stringify({ force }),
    });
    state.isShuttingDown = true;
    if (state.reconnectTimer) {
      window.clearTimeout(state.reconnectTimer);
      state.reconnectTimer = null;
    }
    if (state.eventSource) {
      state.eventSource.close();
      state.eventSource = null;
    }
    const main = document.createElement("main");
    main.className = "stage";
    const panel = document.createElement("section");
    panel.className = "panel composer-card";
    const title = document.createElement("h1");
    title.className = "topbar-title";
    title.textContent = "Tapebox stopped";
    const desc = document.createElement("p");
    desc.className = "field-hint";
    desc.textContent = "The background service has shut down. You can close this window.";
    panel.append(title, desc);
    main.appendChild(panel);
    document.body.replaceChildren(main);
    window.close();
  } catch (err) {
    if (err.status === 409) {
      els.quitMessage.textContent = `${err.data.active_count} download(s) are still running. Quitting now will stop them.`;
      els.quitDialog.showModal();
    } else {
      showToast(err.message, "error");
    }
  }
}

els.quitBtn.addEventListener("click", () => shutdownServer(false));
els.quitKeepBtn.addEventListener("click", () => els.quitDialog.close());
els.quitForceBtn.addEventListener("click", () => {
  els.quitDialog.close();
  shutdownServer(true);
});

/* SSE Connection */
function connectEvents() {
  if (state.isShuttingDown) return;
  if (state.reconnectTimer) {
    window.clearTimeout(state.reconnectTimer);
    state.reconnectTimer = null;
  }
  if (state.eventSource) {
    state.eventSource.close();
  }
  const es = new EventSource("/api/events");
  state.eventSource = es;

  es.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.event === "job_added" || msg.event === "job_update") {
        upsertJob(msg.data, true);
      } else if (msg.event === "job_removed") {
        state.jobs = state.jobs.filter((j) => j.id !== msg.data.id);
        renderAllViews();
      } else if (msg.event === "jobs_cleared") {
        const removed = new Set(msg.data.ids || []);
        state.jobs = state.jobs.filter((j) => !removed.has(j.id));
        renderAllViews();
      } else if (msg.event === "settings_updated") {
        applySettingsToUI(msg.data);
      }
    } catch {
      // Ignore malformed frame
    }
  };

  es.onerror = () => {
    es.close();
    if (state.eventSource === es) {
      state.eventSource = null;
    }
    if (state.isShuttingDown || state.reconnectTimer) return;
    state.reconnectTimer = window.setTimeout(() => {
      state.reconnectTimer = null;
      if (state.isShuttingDown) return;
      loadJobs().catch(() => {});
      connectEvents();
    }, 2000);
  };
}

async function init() {
  updateSystemThemeLabel();
  syncThemeRadios();
  await Promise.all([loadHealth(), loadSettings(), loadJobs()]);
  connectEvents();
}

init();
