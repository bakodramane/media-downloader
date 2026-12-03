(() => {
  "use strict";

  const state = {
    status: null,
    settings: null,
    inspected: null,
    previewMode: "video",
    batchMode: "video",
    filter: "all",
    jobs: new Map(),
    eventSource: null,
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  // ---------- Helpers ----------
  function showToast(message, type = "info") {
    const container = $("#toast-container");
    const el = document.createElement("div");
    el.className = `toast ${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = "0";
      el.style.transition = "opacity 0.25s ease";
      setTimeout(() => el.remove(), 260);
    }, 3600);
  }

  function formatDuration(sec) {
    if (sec === null || sec === undefined || Number.isNaN(Number(sec))) return "";
    const total = Math.max(0, Math.floor(Number(sec)));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const pad = (n) => String(n).padStart(2, "0");
    return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
  }

  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "";
    const units = ["B", "KB", "MB", "GB"];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return `${val.toFixed(val >= 100 ? 0 : 1)} ${units[idx]}`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  async function apiFetch(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const text = await res.text();
    let data = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    if (!res.ok) {
      const detail = data?.detail || data?.message || `Request failed (${res.status})`;
      throw new Error(detail);
    }
    return data;
  }

  // ---------- System Status & Settings ----------
  async function loadStatus() {
    try {
      const status = await apiFetch("/api/status");
      state.status = status;
      const ff = $("#status-ffmpeg");
      ff.classList.remove("ok", "err");
      if (status.ffmpeg_available) {
        ff.classList.add("ok");
        ff.innerHTML = `<span class="dot"></span><span>FFmpeg (${escapeHtml(status.ffmpeg_source)})</span>`;
      } else {
        ff.classList.add("err");
        ff.innerHTML = `<span class="dot"></span><span>FFmpeg Missing</span>`;
      }
      $("#status-ytdlp").textContent = `yt-dlp ${status.yt_dlp_version}${status.portable_mode ? " · Portable" : ""}`;
    } catch (err) {
      showToast(`Status error: ${err.message}`, "error");
    }
  }

  async function loadSettings() {
    try {
      state.settings = await apiFetch("/api/settings");
    } catch (err) {
      showToast(`Failed to load settings: ${err.message}`, "error");
    }
  }

  async function openSettingsModal() {
    if (!state.settings) return;
    await loadStatus();
    $("#set-output-dir").value = state.settings.output_dir || "";
    $("#set-concurrent").value = state.settings.max_concurrent ?? 2;
    $("#set-default-mode").value = state.settings.default_mode || "video";
    $("#set-video-quality").value = state.settings.default_video_quality || "1080";
    $("#set-video-format").value = state.settings.default_video_format || "mp4";
    $("#set-audio-format").value = state.settings.default_audio_format || "mp3";
    $("#set-audio-quality").value = state.settings.default_audio_quality || "192";
    $("#set-cookies").value = state.settings.cookies_from_browser || "";
    $("#set-template").value = state.settings.filename_template || "%(title)s [%(id)s].%(ext)s";

    const autostartBox = $("#autostart-box");
    if (state.status?.autostart_supported) {
      autostartBox.classList.remove("hidden");
      $("#set-autostart").checked = Boolean(state.status.autostart_enabled);
    } else {
      autostartBox.classList.add("hidden");
    }

    if (state.status?.portable_mode) {
      $("#updater-desc").textContent = `Standalone portable edition (yt-dlp ${state.status.yt_dlp_version}).`;
      $("#btn-update-ytdlp").classList.add("hidden");
    } else {
      $("#btn-update-ytdlp").classList.remove("hidden");
    }

    $("#settings-modal").classList.remove("hidden");
  }

  function closeSettingsModal() {
    $("#settings-modal").classList.add("hidden");
  }

  // ---------- Inspection & Preview ----------
  function setPreviewMode(mode) {
    state.previewMode = mode;
    $$("#preview-mode-toggle .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.mode === mode);
    });
    const isAudio = mode === "audio";
    $("#video-quality-group").classList.toggle("hidden", isAudio);
    $("#video-format-group").classList.toggle("hidden", isAudio);
    $("#audio-preset-group").classList.toggle("hidden", !isAudio);
    updateDownloadButtonLabel();
  }

  function updateDownloadButtonLabel() {
    const btn = $("#btn-start-download");
    const info = state.inspected;
    if (!info) return;
    const noun = state.previewMode === "audio" ? "Audio" : "Video";
    if (info.is_playlist) {
      const count = $$(".pl-checkbox:checked").length;
      btn.textContent = `Download ${count} ${noun}${count === 1 ? "" : "s"}`;
      btn.disabled = count === 0;
    } else {
      btn.textContent = `Download ${noun}`;
      btn.disabled = false;
    }
  }

  function renderPreview(data) {
    state.inspected = data;
    $("#preview-card").classList.remove("hidden");
    $("#preview-title").textContent = data.title || "Untitled Media";
    $("#preview-uploader").textContent = data.uploader || data.url;
    $("#preview-platform").textContent = data.platform || "Web";

    const thumbEl = $("#preview-thumb");
    thumbEl.src = data.thumbnail || "";
    thumbEl.style.visibility = data.thumbnail ? "visible" : "hidden";

    const durEl = $("#preview-duration");
    const durText = formatDuration(data.duration);
    if (durText && !data.is_playlist) {
      durEl.textContent = durText;
      durEl.classList.remove("hidden");
    } else {
      durEl.classList.add("hidden");
    }

    // Populate video presets
    const vSel = $("#preview-video-quality");
    vSel.innerHTML = (data.video_presets || [])
      .map((p) => {
        const size = p.filesize_approx ? ` (~${formatBytes(p.filesize_approx)})` : "";
        return `<option value="${escapeHtml(p.quality)}">${escapeHtml(p.label)}${size}</option>`;
      })
      .join("");
    if (state.settings?.default_video_quality) {
      const hasDef = Array.from(vSel.options).some((o) => o.value === state.settings.default_video_quality);
      if (hasDef) vSel.value = state.settings.default_video_quality;
    }
    if (state.settings?.default_video_format) {
      $("#preview-video-format").value = state.settings.default_video_format;
    }

    // Populate audio presets
    const aSel = $("#preview-audio-preset");
    aSel.innerHTML = (data.audio_presets || [])
      .map(
        (p) =>
          `<option value="${escapeHtml(p.ext)}|${escapeHtml(p.quality)}">${escapeHtml(p.label)}</option>`
      )
      .join("");

    // Subtitles
    const subSel = $("#opt-sub-lang");
    const langs = data.subtitles_available?.length ? data.subtitles_available : ["en"];
    subSel.innerHTML = langs.map((l) => `<option value="${escapeHtml(l)}">${escapeHtml(l)}</option>`).join("");
    $("#opt-subtitles").checked = false;
    $("#opt-start-time").value = "";
    $("#opt-end-time").value = "";

    // Playlist UI
    const plBadge = $("#preview-playlist-badge");
    const plSec = $("#playlist-section");
    if (data.is_playlist && data.entries?.length) {
      plBadge.textContent = `Playlist · ${data.entries.length} items`;
      plBadge.classList.remove("hidden");
      plSec.classList.remove("hidden");
      $("#playlist-summary").textContent = `${data.entries.length} items in playlist`;
      $("#playlist-items").innerHTML = data.entries
        .map(
          (e, i) => `
          <label class="playlist-item">
            <input type="checkbox" class="pl-checkbox" data-idx="${i}" checked />
            <span class="playlist-item-title">${i + 1}. ${escapeHtml(e.title)}</span>
            <span class="playlist-item-dur">${formatDuration(e.duration)}</span>
          </label>`
        )
        .join("");
      $$(".pl-checkbox").forEach((cb) => cb.addEventListener("change", updateDownloadButtonLabel));
    } else {
      plBadge.classList.add("hidden");
      plSec.classList.add("hidden");
    }

    setPreviewMode(state.settings?.default_mode || "video");
    $("#preview-card").scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  async function handleInspect(ev) {
    ev.preventDefault();
    const url = $("#url-input").value.trim();
    if (!url) return;

    const btn = $("#btn-inspect");
    btn.disabled = true;
    btn.querySelector(".btn-label").textContent = "Inspecting…";
    btn.querySelector(".spinner").classList.remove("hidden");

    try {
      const data = await apiFetch("/api/inspect", {
        method: "POST",
        body: JSON.stringify({
          url,
          allow_playlist: $("#allow-playlist").checked,
        }),
      });
      renderPreview(data);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      btn.querySelector(".btn-label").textContent = "Inspect";
      btn.querySelector(".spinner").classList.add("hidden");
    }
  }

  async function handleQuickDownload() {
    const url = $("#url-input").value.trim();
    if (!url) {
      showToast("Paste a URL first.", "error");
      return;
    }
    const s = state.settings || {};
    const mode = s.default_mode || "video";
    const payload = {
      url,
      mode,
      quality: mode === "audio" ? s.default_audio_quality || "192" : s.default_video_quality || "1080",
      output_format: mode === "audio" ? s.default_audio_format || "mp3" : s.default_video_format || "mp4",
    };
    try {
      await apiFetch("/api/downloads", { method: "POST", body: JSON.stringify(payload) });
      $("#url-input").value = "";
      showToast("Added to download queue.", "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function handleStartInspectedDownload() {
    const info = state.inspected;
    if (!info) return;

    const mode = state.previewMode;
    let quality = "best";
    let output_format = "mp4";

    if (mode === "audio") {
      const [ext, bitrate] = ($("#preview-audio-preset").value || "mp3|192").split("|");
      output_format = ext;
      quality = bitrate;
    } else {
      quality = $("#preview-video-quality").value || "best";
      output_format = $("#preview-video-format").value || "mp4";
    }

    const common = {
      mode,
      quality,
      output_format,
      subtitles: $("#opt-subtitles").checked,
      subtitle_lang: $("#opt-sub-lang").value || "en",
      start_time: $("#opt-start-time").value.trim() || null,
      end_time: $("#opt-end-time").value.trim() || null,
      embed_metadata: $("#opt-metadata").checked,
    };

    try {
      if (info.is_playlist) {
        const selected = $$(".pl-checkbox:checked").map((cb) => info.entries[Number(cb.dataset.idx)]);
        if (!selected.length) return;
        const items = selected.map((entry) => ({
          ...common,
          url: entry.url,
          title_hint: entry.title,
          thumbnail_hint: entry.thumbnail || info.thumbnail,
          platform_hint: info.platform,
        }));
        await apiFetch("/api/downloads/batch", {
          method: "POST",
          body: JSON.stringify({ items }),
        });
        showToast(`Queued ${items.length} downloads from playlist.`, "success");
      } else {
        await apiFetch("/api/downloads", {
          method: "POST",
          body: JSON.stringify({
            ...common,
            url: info.url,
            title_hint: info.title,
            thumbnail_hint: info.thumbnail,
            platform_hint: info.platform,
          }),
        });
        showToast("Download started!", "success");
      }
      $("#preview-card").classList.add("hidden");
      $("#url-input").value = "";
      state.inspected = null;
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // ---------- Batch Mode ----------
  function setBatchMode(mode) {
    state.batchMode = mode;
    $$("#batch-mode-toggle .seg-btn").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
    const qSel = $("#batch-quality");
    const fSel = $("#batch-format");
    if (mode === "audio") {
      qSel.innerHTML = `
        <option value="320">320 kbps</option>
        <option value="192" selected>192 kbps</option>
        <option value="128">128 kbps</option>`;
      fSel.innerHTML = `
        <option value="mp3" selected>MP3</option>
        <option value="m4a">M4A</option>
        <option value="opus">Opus</option>
        <option value="flac">FLAC</option>
        <option value="wav">WAV</option>`;
    } else {
      qSel.innerHTML = `
        <option value="best">Best Video Quality</option>
        <option value="2160">2160p (4K)</option>
        <option value="1080" selected>1080p (Full HD)</option>
        <option value="720">720p (HD)</option>
        <option value="480">480p (SD)</option>`;
      fSel.innerHTML = `
        <option value="mp4" selected>MP4</option>
        <option value="mkv">MKV</option>
        <option value="webm">WebM</option>`;
    }
  }

  async function handleBatchDownload() {
    const raw = $("#batch-urls").value;
    const urls = raw
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line.length > 0);
    if (!urls.length) {
      showToast("Paste at least one URL.", "error");
      return;
    }
    const items = urls.map((url) => ({
      url,
      mode: state.batchMode,
      quality: $("#batch-quality").value,
      output_format: $("#batch-format").value,
    }));
    try {
      await apiFetch("/api/downloads/batch", {
        method: "POST",
        body: JSON.stringify({ items }),
      });
      $("#batch-urls").value = "";
      showToast(`Queued ${items.length} URLs.`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  // ---------- Queue Rendering & SSE ----------
  function renderQueue() {
    const allJobs = Array.from(state.jobs.values()).sort((a, b) =>
      (b.created_at || "").localeCompare(a.created_at || "")
    );
    const activeCount = allJobs.filter((j) => ["queued", "downloading", "processing"].includes(j.status)).length;
    $("#queue-subtitle").textContent = `${activeCount} active · ${allJobs.length} total`;

    const filtered = allJobs.filter((j) => {
      if (state.filter === "active") return ["queued", "downloading", "processing"].includes(j.status);
      if (state.filter === "completed") return j.status === "completed";
      if (state.filter === "failed") return ["failed", "cancelled"].includes(j.status);
      return true;
    });

    const listEl = $("#queue-list");
    if (!filtered.length) {
      listEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">↓</div>
          <p>${allJobs.length ? "No downloads match this filter" : "No downloads yet"}</p>
          <span>${allJobs.length ? "Switch filter pills to view other items." : "Paste a link above to inspect formats or start downloading immediately."}</span>
        </div>`;
      return;
    }

    listEl.innerHTML = filtered
      .map((job) => {
        const isActive = ["queued", "downloading", "processing"].includes(job.status);
        const pct = Math.min(100, Math.max(0, Number(job.progress || 0)));
        const qualityTag =
          job.mode === "audio"
            ? `${job.output_format.toUpperCase()} ${job.quality !== "0" ? `${job.quality}k` : ""}`
            : `${job.quality === "best" ? "Best" : `${job.quality}p`} · ${job.output_format.toUpperCase()}`;

        const statsParts = [];
        if (job.status === "downloading") {
          statsParts.push(`${pct.toFixed(1)}%`);
          if (job.speed) statsParts.push(`${formatBytes(job.speed)}/s`);
          if (job.eta !== null && job.eta !== undefined) statsParts.push(`ETA ${formatDuration(job.eta)}`);
          if (job.total_bytes) {
            statsParts.push(`${formatBytes(job.downloaded_bytes)} / ${formatBytes(job.total_bytes)}`);
          }
        } else if (job.status === "processing") {
          statsParts.push("Merging / converting with FFmpeg…");
        } else if (job.status === "completed") {
          if (job.filesize) statsParts.push(formatBytes(job.filesize));
          if (job.filename) statsParts.push(job.filename);
        } else if (job.status === "queued") {
          statsParts.push("Waiting for available download slot…");
        }

        const thumbHtml = job.thumbnail
          ? `<img src="${escapeHtml(job.thumbnail)}" alt="" loading="lazy" />`
          : `<span>${job.mode === "audio" ? "♪" : "▶"}</span>`;

        const actionButtons = isActive
          ? `<button class="btn btn-danger btn-sm" data-action="cancel" data-id="${job.id}">Cancel</button>`
          : job.status === "completed"
          ? `<button class="btn btn-secondary btn-sm" data-action="open" data-id="${job.id}">Open Folder</button>
             <button class="btn btn-ghost btn-sm" data-action="delete" data-id="${job.id}" title="Remove from history">✕</button>`
          : `<button class="btn btn-secondary btn-sm" data-action="retry" data-id="${job.id}">Retry</button>
             <button class="btn btn-ghost btn-sm" data-action="delete" data-id="${job.id}" title="Remove">✕</button>`;

        return `
          <div class="job-item" data-job-id="${job.id}">
            <div class="job-thumb">${thumbHtml}</div>
            <div class="job-body">
              <div class="job-top">
                <div class="job-title" title="${escapeHtml(job.title)}">${escapeHtml(job.title)}</div>
                <span class="status-badge status-${job.status}">${escapeHtml(job.status)}</span>
              </div>
              <div class="job-meta">
                <span>${escapeHtml(job.platform)}</span>
                <span>·</span>
                <span>${escapeHtml(job.mode.toUpperCase())} (${escapeHtml(qualityTag.trim())})</span>
              </div>
              <div class="progress-track">
                <div class="progress-fill ${job.status}" style="width: ${pct}%"></div>
              </div>
              <div class="job-stats">${statsParts.map((s) => `<span>${escapeHtml(s)}</span>`).join("")}</div>
              ${job.error ? `<div class="job-error">${escapeHtml(job.error)}</div>` : ""}
            </div>
            <div class="job-actions">${actionButtons}</div>
          </div>`;
      })
      .join("");
  }

  function connectEvents() {
    if (state.eventSource) state.eventSource.close();
    const es = new EventSource("/api/events");
    state.eventSource = es;

    es.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === "snapshot") {
          state.jobs.clear();
          (msg.jobs || []).forEach((j) => state.jobs.set(j.id, j));
          renderQueue();
        } else if (msg.type === "job_update" && msg.job) {
          const prev = state.jobs.get(msg.job.id);
          state.jobs.set(msg.job.id, msg.job);
          if (prev && prev.status !== "completed" && msg.job.status === "completed") {
            showToast(`Completed: ${msg.job.title}`, "success");
          }
          renderQueue();
        } else if (msg.type === "job_deleted") {
          state.jobs.delete(msg.id);
          renderQueue();
        } else if (msg.type === "jobs_cleared") {
          for (const [id, job] of state.jobs.entries()) {
            if (["completed", "failed", "cancelled"].includes(job.status)) {
              state.jobs.delete(id);
            }
          }
          renderQueue();
        }
      } catch {
        // Ignore malformed heartbeat
      }
    };

    es.onerror = () => {
      es.close();
      setTimeout(connectEvents, 3000);
    };
  }

  // ---------- Event Wiring ----------
  function bindEvents() {
    // Tabs
    $$(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        $$(".tab-btn").forEach((b) => b.classList.remove("active"));
        $$(".tab-panel").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        $(`#tab-${btn.dataset.tab}`).classList.add("active");
      });
    });

    // Clipboard paste
    $("#btn-paste").addEventListener("click", async () => {
      try {
        const text = await navigator.clipboard.readText();
        if (text) {
          $("#url-input").value = text.trim();
          $("#url-input").focus();
        }
      } catch {
        showToast("Clipboard access blocked by browser. Press Ctrl+V.", "error");
      }
    });

    $("#inspect-form").addEventListener("submit", handleInspect);
    $("#btn-quick-dl").addEventListener("click", handleQuickDownload);
    $("#btn-start-download").addEventListener("click", handleStartInspectedDownload);
    $("#btn-close-preview").addEventListener("click", () => {
      $("#preview-card").classList.add("hidden");
      state.inspected = null;
    });

    // Playlist select all / none
    $("#btn-pl-all").addEventListener("click", () => {
      $$(".pl-checkbox").forEach((cb) => (cb.checked = true));
      updateDownloadButtonLabel();
    });
    $("#btn-pl-none").addEventListener("click", () => {
      $$(".pl-checkbox").forEach((cb) => (cb.checked = false));
      updateDownloadButtonLabel();
    });

    // Mode toggles
    $$("#preview-mode-toggle .seg-btn").forEach((b) =>
      b.addEventListener("click", () => setPreviewMode(b.dataset.mode))
    );
    $$("#batch-mode-toggle .seg-btn").forEach((b) =>
      b.addEventListener("click", () => setBatchMode(b.dataset.mode))
    );
    $("#btn-batch-download").addEventListener("click", handleBatchDownload);

    // Queue filters & actions
    $$("#queue-filters .filter-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        $$("#queue-filters .filter-pill").forEach((p) => p.classList.remove("active"));
        pill.classList.add("active");
        state.filter = pill.dataset.filter;
        renderQueue();
      });
    });

    $("#btn-clear-finished").addEventListener("click", async () => {
      try {
        await apiFetch("/api/downloads", { method: "DELETE" });
        showToast("Cleared finished downloads.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    $("#queue-list").addEventListener("click", async (ev) => {
      const btn = ev.target.closest("button[data-action]");
      if (!btn) return;
      const { action, id } = btn.dataset;
      try {
        if (action === "cancel" || action === "delete") {
          await apiFetch(`/api/downloads/${id}`, { method: "DELETE" });
        } else if (action === "retry") {
          await apiFetch(`/api/downloads/${id}/retry`, { method: "POST" });
          showToast("Re-queued download.", "success");
        } else if (action === "open") {
          await apiFetch(`/api/open-folder/${id}`, { method: "POST" });
        }
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Header actions
    $("#btn-open-folder").addEventListener("click", async () => {
      try {
        await apiFetch("/api/open-output-dir", { method: "POST" });
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    $("#btn-settings").addEventListener("click", openSettingsModal);
    $("#btn-close-settings").addEventListener("click", closeSettingsModal);
    $("#btn-cancel-settings").addEventListener("click", closeSettingsModal);
    $("#settings-modal").addEventListener("click", (ev) => {
      if (ev.target.id === "settings-modal") closeSettingsModal();
    });

    $("#settings-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const payload = {
        output_dir: $("#set-output-dir").value.trim(),
        max_concurrent: Number($("#set-concurrent").value),
        default_mode: $("#set-default-mode").value,
        default_video_quality: $("#set-video-quality").value,
        default_video_format: $("#set-video-format").value,
        default_audio_format: $("#set-audio-format").value,
        default_audio_quality: $("#set-audio-quality").value,
        cookies_from_browser: $("#set-cookies").value || null,
        filename_template: $("#set-template").value.trim(),
      };
      try {
        state.settings = await apiFetch("/api/settings", {
          method: "PUT",
          body: JSON.stringify(payload),
        });
        closeSettingsModal();
        showToast("Settings saved.", "success");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    $("#set-autostart").addEventListener("change", async (ev) => {
      const enabled = ev.target.checked;
      try {
        const res = await apiFetch("/api/autostart", {
          method: "POST",
          body: JSON.stringify({ enabled }),
        });
        if (state.status) state.status.autostart_enabled = res.autostart_enabled;
        showToast(res.message, "success");
      } catch (err) {
        ev.target.checked = !enabled;
        showToast(err.message, "error");
      }
    });

    $("#btn-update-ytdlp").addEventListener("click", async () => {
      const btn = $("#btn-update-ytdlp");
      btn.disabled = true;
      btn.textContent = "Updating…";
      try {
        const res = await apiFetch("/api/update-ytdlp", { method: "POST" });
        showToast(res.message, "success");
        await loadStatus();
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        btn.disabled = false;
        btn.textContent = "Update yt-dlp";
      }
    });

    // Theme toggle
    const savedTheme = localStorage.getItem("sf-theme") || "dark";
    document.documentElement.setAttribute("data-theme", savedTheme);
    $("#btn-theme").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "dark";
      const next = cur === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("sf-theme", next);
    });
  }

  // ---------- Init ----------
  async function init() {
    bindEvents();
    await Promise.all([loadStatus(), loadSettings()]);
    connectEvents();
  }

  init();
})();
