/**
 * surveys.js – Survey list screen logic.
 *
 * Provides:
 *   loadSurveyList()           – fetch /api/surveys and render the table
 *   openSurvey(surveyNo, vid)  – open a VID in the editor
 *   closeSurvey()              – save + return to the survey list
 */

"use strict";

// apiUrl: resolve a /api/... path relative to EDITOR_BASE prefix (set by template).
// surveys.js defines its own copy so it does not depend on editor.js load order.
function apiUrl(path) {
  const base = (typeof window.EDITOR_BASE === "string") ? window.EDITOR_BASE : "";
  return base + path;
}

// ---------------------------------------------------------------------------
// Busy-lock state  – prevents concurrent API calls while an operation runs
// ---------------------------------------------------------------------------

let _busy = false;

/**
 * Show or hide the survey-list busy overlay.
 * @param {boolean} busy
 * @param {string}  [msg]   Status text shown in the bar
 */
function _setBusy(busy, msg) {
  _busy = busy;
  const overlay = document.getElementById("survey-busy-overlay");
  const label   = document.getElementById("survey-busy-label");
  const bar     = document.getElementById("survey-busy-bar");
  const refresh = document.getElementById("btn-refresh-surveys");

  if (!overlay) return;

  if (busy) {
    if (label) label.textContent = msg || "Working…";
    overlay.classList.remove("hidden");
    if (refresh) { refresh.disabled = true; refresh.style.opacity = "0.4"; }
    // Animate progress bar (indeterminate)
    if (bar) {
      bar.style.transition = "none";
      bar.style.width = "0%";
      requestAnimationFrame(() => {
        bar.style.transition = "width 18s cubic-bezier(0.1,0.6,0.3,1)";
        bar.style.width = "82%";
      });
    }
  } else {
    // Flash to 100% then hide
    if (bar) {
      bar.style.transition = "width 0.25s ease";
      bar.style.width = "100%";
    }
    setTimeout(() => {
      overlay.classList.add("hidden");
      if (bar) { bar.style.transition = "none"; bar.style.width = "0%"; }
      if (refresh) { refresh.disabled = false; refresh.style.opacity = ""; }
    }, 320);
  }
}

// ---------------------------------------------------------------------------
// Public API (called by editor.js and the HTML)
// ---------------------------------------------------------------------------

/**
 * Fetch the survey list from the server and render it.
 * Called on page load and by the Refresh button.
 */
async function loadSurveyList() {
  const loading = document.getElementById("survey-loading");
  const errEl   = document.getElementById("survey-error");
  const container = document.getElementById("survey-table-container");

  loading.classList.remove("hidden");
  errEl.classList.add("hidden");
  container.classList.add("hidden");

  let data;
  try {
    const res = await fetch(apiUrl("/api/surveys"));
    data = await res.json();
  } catch (err) {
    loading.classList.add("hidden");
    errEl.textContent = "⚠ Could not reach server: " + err.message;
    errEl.classList.remove("hidden");
    return;
  }

  loading.classList.add("hidden");

  if (!data.ok) {
    errEl.textContent = "⚠ Server error loading surveys.";
    errEl.classList.remove("hidden");
    return;
  }

  _renderSurveyTable(data);
  container.classList.remove("hidden");

  // Storage write-check banner
  const banner = document.getElementById("storage-banner");
  if (banner) {
    const writable = data.storage && data.storage.writable;
    banner.classList.toggle("hidden", writable !== false);
  }

  // Deep-link check: if URL had ?survey=...&vid=..., auto-open it once
  if (window._pendingOpenSurvey) {
    const { survey_no, vid } = window._pendingOpenSurvey;
    window._pendingOpenSurvey = null;
    openSurvey(survey_no, vid, null, true);
  }
}

/**
 * Open a specific VID for editing.
 * Called when the user clicks a survey row or via popstate/deep-link.
 */
async function openSurvey(surveyNo, vid, gotoFrame, fromPopstate = false) {
  if (_busy) return;  // block concurrent operations

  _setBusy(true, `Opening ${vid}…`);

  let data;
  try {
    const res = await fetch(apiUrl("/api/open_survey"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ survey_no: surveyNo, vid }),
    });
    data = await res.json();
  } catch (err) {
    _setBusy(false);
    toast("⚠ Network error opening survey: " + err.message, "error");
    return;
  }

  _setBusy(false);

  if (!data.ok) {
    const msg = (data.errors || ["Unknown error"]).join(" · ");
    toast("⚠ " + msg, "error");
    return;
  }

  // Determine which frame to open based on status / explicit gotoFrame.
  if (gotoFrame === undefined || gotoFrame === null) {
    const status   = data.status || "Not touched";
    const lastEdit = data.last_edited_frame;
    const lastIdx  = Array.isArray(data.frame_indices) && data.frame_indices.length > 0
                       ? data.frame_indices[data.frame_indices.length - 1]
                       : 0;
    if (status === "Complete") {
      gotoFrame = lastIdx;
    } else if (status === "Incomplete" && lastEdit !== null && lastEdit !== undefined) {
      gotoFrame = lastEdit;
    } else {
      gotoFrame = 0;
    }
  }

  data._gotoFrame = gotoFrame;
  window._currentSurveyNo = surveyNo;
  window._currentVid = vid;

  // Manage browser history popstate
  if (!fromPopstate) {
    const newUrl = `?survey=${encodeURIComponent(surveyNo)}&vid=${encodeURIComponent(vid)}`;
    history.pushState({ screen: "editor", survey_no: surveyNo, vid: vid, gotoFrame: gotoFrame }, "", newUrl);
  }

  _setBackLoading(false);
  _editorOpenSurvey(data);
}

function _setBackLoading(loading) {
  const btnBack = document.getElementById("btn-back-surveys");
  const arrowIcon = document.getElementById("back-arrow-icon");
  const spinner = document.getElementById("back-spinner");
  const loaderText = document.getElementById("back-loader-text");
  const closingHud = document.getElementById("closing-hud-pill");

  if (btnBack) {
    btnBack.disabled = loading;
    btnBack.classList.toggle("loading", loading);
    btnBack.setAttribute("aria-busy", loading ? "true" : "false");
    btnBack.title = loading ? "Closing and saving survey…" : "Back to Survey List";
  }
  if (arrowIcon) arrowIcon.classList.toggle("hidden", loading);
  if (spinner) spinner.classList.toggle("hidden", !loading);
  if (loaderText) loaderText.classList.toggle("hidden", !loading);
  if (closingHud) closingHud.classList.toggle("hidden", !loading);
}

/**
 * Called by the ← Surveys button. Saves the current VID and returns to
 * the survey list screen. Shows an inline spinner & task-in-progress indicator.
 */
async function closeSurvey(fromPopstate = false) {
  _setBackLoading(true);

  // show_spinner_on_editor while closing (the save can take a moment)
  const saveStatus = document.getElementById("save-status");
  if (saveStatus) saveStatus.textContent = "Saving…";

  let data;
  try {
    const res = await fetch(apiUrl("/api/close_survey"), { method: "POST" });
    data = await res.json();
  } catch (err) {
    toast("⚠ Network error while closing: " + err.message, "error");
    data = { ok: false };
  }

  if (!data.ok) {
    toast("⚠ Save failed – check console", "error");
  }

  window._currentSurveyNo = null;
  window._currentVid = null;

  // Manage browser history popstate
  if (!fromPopstate) {
    history.pushState({ screen: "surveys" }, "", window.location.pathname);
  }

  // Return to the survey list regardless of save success
  document.getElementById("main-layout").classList.add("hidden");
  document.getElementById("survey-screen").classList.remove("hidden");
  if (saveStatus) saveStatus.textContent = "";
  _setBackLoading(false);
  await loadSurveyList();
}

// ---------------------------------------------------------------------------
// Rendering helpers
// ---------------------------------------------------------------------------

function _renderSurveyTable(data) {
  const container = document.getElementById("survey-table-container");
  const surveys   = data.surveys || [];

  // Update root label from the first VID's path
  const rootLabel = document.getElementById("survey-root-label");
  const totalVids = surveys.reduce((s, g) => s + (g.vids ? g.vids.length : 0), 0);
  if (rootLabel) {
    rootLabel.textContent = `${surveys.length} survey(s) · ${totalVids} VID(s) · last-N window: ${data.last_n} frames`;
  }

  // Calculate live statistics for the stats strip
  let statCompleteCount = 0;
  let statIncompleteCount = 0;
  let statUntouchedCount = 0;

  for (const group of surveys) {
    for (const v of (group.vids || [])) {
      if (v.status === "Complete") statCompleteCount++;
      else if (v.status === "Incomplete") statIncompleteCount++;
      else statUntouchedCount++;
    }
  }

  const statTotalEl      = document.getElementById("stat-total");
  const statCompleteEl   = document.getElementById("stat-complete");
  const statIncompleteEl = document.getElementById("stat-incomplete");
  const statUntouchedEl  = document.getElementById("stat-untouched");

  if (statTotalEl)      statTotalEl.textContent      = `${totalVids} VIDs`;
  if (statCompleteEl)   statCompleteEl.textContent   = `${statCompleteCount} Complete`;
  if (statIncompleteEl) statIncompleteEl.textContent = `${statIncompleteCount} Incomplete`;
  if (statUntouchedEl)  statUntouchedEl.textContent  = `${statUntouchedCount} Untouched`;

  if (surveys.length === 0) {
    container.innerHTML = `
      <div class="survey-empty">
        <div class="survey-empty-icon">📂</div>
        <p>No surveys found in <code>processed/survey*/VID*/</code>.</p>
        <p class="survey-empty-hint">Make sure ROOT_DIR is set correctly in <code>.env</code>.</p>
      </div>`;
    return;
  }

  const filterEl  = document.getElementById("survey-filter");
  const searchEl  = document.getElementById("survey-search");
  const clearBtn  = document.getElementById("survey-search-clear");
  const filterVal = filterEl ? filterEl.value : "all";
  const searchVal = searchEl ? searchEl.value.trim().toLowerCase() : "";

  if (clearBtn) {
    clearBtn.classList.toggle("hidden", searchVal.length === 0);
  }

  let html = `
    <table class="survey-table" id="survey-table">
      <thead>
        <tr>
          <th style="width: 24px;"></th>
          <th>VID</th>
          <th>Frames</th>
          <th>Status</th>
          <th>Edits</th>
          <th>Last activity</th>
          <th></th>
        </tr>
      </thead>
      <tbody>`;

  window._collapsedGroups = window._collapsedGroups || {};

  for (const group of surveys) {
    const { survey_no, vids } = group;
    const surveyName = `survey${survey_no}`;
    const isCollapsed = !!window._collapsedGroups[survey_no];

    // Summary counts for the group header
    const complete   = vids.filter(v => v.status === "Complete").length;
    const total      = vids.length;

    // Filter vids according to search + status filter
    const visibleVids = vids.filter(v => {
      if (filterVal !== "all" && v.status !== filterVal) return false;
      if (searchVal && !v.vid.toLowerCase().includes(searchVal)) return false;
      return true;
    });

    if (visibleVids.length === 0) continue;

    html += `
      <tr class="survey-group-header" onclick="toggleSurveyGroup(${survey_no})" title="Click to collapse / expand ${surveyName}">
        <td colspan="7">
          <span class="survey-group-name">
            <span class="survey-group-toggle-icon" id="toggle-icon-${survey_no}">${isCollapsed ? '▶' : '▼'}</span>
            ${surveyName}
          </span>
          <span class="survey-group-summary">${complete} / ${total} complete</span>
        </td>
      </tr>`;

    for (const v of visibleVids) {
      const statusClass = _statusClass(v.status);
      const framesStr   = v.num_frames != null ? v.num_frames : "—";
      const actStr      = v.last_activity ? _fmtDate(v.last_activity) : "—";

      // Compute goto frame for this row
      let gotoFrame = 0;
      if (v.status === "Complete") {
        gotoFrame = v.num_frames != null ? Math.max(0, v.num_frames - 1) : 0;
      } else if (v.status === "Incomplete" && v.last_edited_frame != null) {
        gotoFrame = v.last_edited_frame;
      }

      html += `
        <tr class="survey-vid-row survey-group-rows-${survey_no} ${isCollapsed ? 'hidden' : ''}"
            id="row-${surveyName}-${v.vid}"
            onclick="openSurvey(${survey_no}, '${_escAttr(v.vid)}', ${gotoFrame})"
            title="Click to open ${_escAttr(v.vid)} — ${v.status}">
          <td style="width: 24px;"></td>
          <td class="vid-name">${_esc(v.vid)}</td>
          <td class="vid-frames">${framesStr}</td>
          <td><span class="status-badge status-${statusClass}">${_esc(v.status)}</span></td>
          <td class="vid-edits">${v.edited_count}</td>
          <td class="vid-activity">${actStr}</td>
          <td class="vid-actions" onclick="event.stopPropagation()">
            <button class="btn-survey-delete"
              title="Delete processed output + reset log"
              onclick="deleteSurvey(${survey_no}, '${_escAttr(v.vid)}', this)">🗑</button>
          </td>
        </tr>`;
    }
  }

  html += `</tbody></table>`;
  container.innerHTML = html;

  // Wire filter + search to re-render without re-fetching
  const filterEl2 = document.getElementById("survey-filter");
  const searchEl2 = document.getElementById("survey-search");
  if (filterEl2 && !filterEl2._wired) {
    filterEl2._wired = true;
    filterEl2.addEventListener("change", () => _applyFilters(data));
  }
  if (searchEl2 && !searchEl2._wired) {
    searchEl2._wired = true;
    searchEl2.addEventListener("input", () => _applyFilters(data));
  }
}

function _applyFilters(data) {
  _renderSurveyTable(data);
}

function clearSearch() {
  const searchEl = document.getElementById("survey-search");
  if (searchEl) {
    searchEl.value = "";
    searchEl.dispatchEvent(new Event("input"));
    searchEl.focus();
  }
}

function toggleSurveyGroup(surveyNo) {
  window._collapsedGroups = window._collapsedGroups || {};
  window._collapsedGroups[surveyNo] = !window._collapsedGroups[surveyNo];
  const collapsed = window._collapsedGroups[surveyNo];

  const icon = document.getElementById(`toggle-icon-${surveyNo}`);
  if (icon) icon.textContent = collapsed ? "▶" : "▼";

  const rows = document.querySelectorAll(`.survey-group-rows-${surveyNo}`);
  rows.forEach(r => r.classList.toggle("hidden", collapsed));
}

/**
 * Delete processed output + log for a VID after user confirmation.
 */
async function deleteSurvey(surveyNo, vid, btnEl) {
  if (_busy) return;  // block if another operation is in progress

  if (!confirm(`Delete all processed output and reset log for:\n\n${vid}\n\nThis cannot be undone.`)) return;

  _setBusy(true, `Deleting ${vid}…`);

  let data;
  try {
    const res = await fetch(apiUrl("/api/survey/delete"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ survey_no: surveyNo, vid }),
    });
    data = await res.json();
  } catch (err) {
    _setBusy(false);
    toast("⚠ Network error: " + err.message, "error");
    return;
  }

  if (data.ok) {
    _setBusy(true, `✓ ${vid} deleted — refreshing list…`);
    toast(`✓ ${vid} reset — processed output deleted`, "success");
    await loadSurveyList();
    _setBusy(false);
  } else {
    _setBusy(false);
    toast("⚠ Delete failed: " + (data.error || "unknown"), "error");
  }
}

function _statusClass(status) {
  if (status === "Complete")    return "complete";
  if (status === "Incomplete")  return "incomplete";
  return "not-touched";
}

function _fmtDate(iso) {
  try {
    const d = new Date(iso);
    return d.toLocaleString(undefined, {
      month: "short", day: "numeric",
      hour: "2-digit", minute: "2-digit",
    });
  } catch { return iso; }
}

function _esc(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function _escAttr(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

// ---------------------------------------------------------------------------
// Popstate & Modal Event Handlers
// ---------------------------------------------------------------------------

window.addEventListener("popstate", async (e) => {
  const state = e.state;
  const mainLayout = document.getElementById("main-layout");
  const isEditorVisible = mainLayout && !mainLayout.classList.contains("hidden");

  // If a modal is open, dismiss it
  const switcherModal = document.getElementById("survey-switcher-modal");
  if (switcherModal && !switcherModal.classList.contains("hidden")) {
    closeSurveySwitcher();
    return;
  }
  const bulkModal = document.getElementById("bulk-delete-modal");
  if (bulkModal && !bulkModal.classList.contains("hidden")) {
    if (typeof closeBulkDeleteModal === "function") closeBulkDeleteModal();
    return;
  }
  const setupModal = document.getElementById("setup-modal");
  if (setupModal && !setupModal.classList.contains("hidden")) {
    setupModal.classList.add("hidden");
    return;
  }

  // Screen transition based on history state
  if (state && state.screen === "editor" && state.survey_no !== undefined && state.vid) {
    if (!isEditorVisible) {
      await openSurvey(state.survey_no, state.vid, state.gotoFrame, true);
    }
  } else {
    if (isEditorVisible) {
      await closeSurvey(true);
    }
  }
});

// Setup modal click outside & escape dismissal
document.addEventListener("DOMContentLoaded", () => {
  // Deep link detection from initial search query
  const urlParams = new URLSearchParams(window.location.search);
  const surveyParam = urlParams.get("survey");
  const vidParam = urlParams.get("vid");
  if (surveyParam && vidParam) {
    window._pendingOpenSurvey = {
      survey_no: parseInt(surveyParam, 10),
      vid: vidParam,
    };
    if (!history.state) {
      history.replaceState({ screen: "editor", survey_no: parseInt(surveyParam, 10), vid: vidParam }, "", window.location.search);
    }
  } else {
    if (!history.state) {
      history.replaceState({ screen: "surveys" }, "", window.location.pathname);
    }
  }

  // Backdrop click listener to close modals
  document.querySelectorAll(".modal-overlay").forEach(modal => {
    modal.addEventListener("click", (e) => {
      if (e.target === modal) {
        if (modal.id === "bulk-delete-modal" && typeof closeBulkDeleteModal === "function") {
          closeBulkDeleteModal();
        } else if (modal.id === "survey-switcher-modal") {
          closeSurveySwitcher();
        } else {
          modal.classList.add("hidden");
        }
      }
    });
  });

  // Global Escape key closes any active modal dialog
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const switcherModal = document.getElementById("survey-switcher-modal");
      if (switcherModal && !switcherModal.classList.contains("hidden")) {
        closeSurveySwitcher();
        return;
      }
      const setupModal = document.getElementById("setup-modal");
      if (setupModal && !setupModal.classList.contains("hidden")) {
        setupModal.classList.add("hidden");
        return;
      }
      const bulkModal = document.getElementById("bulk-delete-modal");
      if (bulkModal && !bulkModal.classList.contains("hidden")) {
        if (typeof closeBulkDeleteModal === "function") closeBulkDeleteModal();
      }
    }
  });

  // Switcher live search input wiring
  const switcherSearch = document.getElementById("switcher-search");
  const switcherClear = document.getElementById("switcher-search-clear");
  if (switcherSearch) {
    switcherSearch.addEventListener("input", () => {
      const val = switcherSearch.value.trim();
      if (switcherClear) switcherClear.classList.toggle("hidden", val.length === 0);
      if (_switcherSurveysData) _renderSwitcherList(_switcherSurveysData);
    });
  }

  // Initialize theme icon state
  const currentTheme = document.documentElement.getAttribute("data-theme") || "light";
  _updateThemeIcons(currentTheme);
});

// ---------------------------------------------------------------------------
// Survey & Dataset Switcher (Settings)
// ---------------------------------------------------------------------------

let _switcherSurveysData = null;
window._switcherCollapsed = window._switcherCollapsed || {};

async function openSurveySwitcher() {
  const modal = document.getElementById("survey-switcher-modal");
  const loading = document.getElementById("switcher-loading");
  const errorEl = document.getElementById("switcher-error");
  const listEl = document.getElementById("switcher-list");
  const searchInput = document.getElementById("switcher-search");
  const searchClear = document.getElementById("switcher-search-clear");

  if (!modal) return;

  modal.classList.remove("hidden");
  if (searchInput) {
    searchInput.value = "";
    if (searchClear) searchClear.classList.add("hidden");
    setTimeout(() => searchInput.focus(), 80);
  }

  loading.classList.remove("hidden");
  errorEl.classList.add("hidden");
  listEl.innerHTML = "";

  try {
    const res = await fetch(apiUrl("/api/surveys"));
    const data = await res.json();
    loading.classList.add("hidden");

    if (!data.ok) {
      errorEl.textContent = "⚠ Failed to load survey list";
      errorEl.classList.remove("hidden");
      return;
    }

    _switcherSurveysData = data;

    // Reset accordion: expand ONLY the active survey by default, collapse others
    window._switcherCollapsed = {};
    const activeSurvey = window._currentSurveyNo;
    for (const group of (data.surveys || [])) {
      if (group.survey_no === activeSurvey) {
        window._switcherCollapsed[group.survey_no] = false;
      } else {
        window._switcherCollapsed[group.survey_no] = true;
      }
    }

    _renderSwitcherList(data);
  } catch (err) {
    loading.classList.add("hidden");
    errorEl.textContent = "⚠ Network error: " + err.message;
    errorEl.classList.remove("hidden");
  }
}

function closeSurveySwitcher() {
  const modal = document.getElementById("survey-switcher-modal");
  if (modal) modal.classList.add("hidden");
}

function clearSwitcherSearch() {
  const searchInput = document.getElementById("switcher-search");
  const searchClear = document.getElementById("switcher-search-clear");
  if (searchInput) {
    searchInput.value = "";
    if (searchClear) searchClear.classList.add("hidden");
    if (_switcherSurveysData) _renderSwitcherList(_switcherSurveysData);
    searchInput.focus();
  }
}

function toggleSwitcherGroup(surveyNo) {
  window._switcherCollapsed[surveyNo] = !window._switcherCollapsed[surveyNo];
  const isCollapsed = window._switcherCollapsed[surveyNo];

  const chevron = document.getElementById(`switcher-chevron-${surveyNo}`);
  if (chevron) chevron.textContent = isCollapsed ? "▶" : "▼";

  const items = document.getElementById(`switcher-items-${surveyNo}`);
  if (items) items.classList.toggle("hidden", isCollapsed);
}

function _renderSwitcherList(data) {
  const listEl = document.getElementById("switcher-list");
  const searchInput = document.getElementById("switcher-search");
  const query = searchInput ? searchInput.value.trim().toLowerCase() : "";
  const surveys = data.surveys || [];
  const activeSurvey = window._currentSurveyNo;
  const activeVid = window._currentVid;

  if (surveys.length === 0) {
    listEl.innerHTML = `<div class="survey-empty" style="padding: 24px;">No survey datasets discovered.</div>`;
    return;
  }

  let html = "";
  let matchCount = 0;

  for (const group of surveys) {
    const { survey_no, vids } = group;
    const surveyName = `Survey ${survey_no}`;
    const complete = vids.filter(v => v.status === "Complete").length;
    const total = vids.length;

    // Filter vids according to search query
    const filteredVids = vids.filter(v => {
      if (!query) return true;
      return v.vid.toLowerCase().includes(query) || surveyName.toLowerCase().includes(query);
    });

    if (filteredVids.length === 0) continue;
    matchCount++;

    // Force expanded state when actively searching so all matches appear
    const isCollapsed = query ? false : !!window._switcherCollapsed[survey_no];

    html += `
      <div class="switcher-group" id="switcher-group-${survey_no}">
        <div class="switcher-group-header" onclick="toggleSwitcherGroup(${survey_no})" title="Toggle ${surveyName}">
          <span class="switcher-group-title">
            <span class="switcher-group-chevron" id="switcher-chevron-${survey_no}">${isCollapsed ? "▶" : "▼"}</span>
            ${surveyName}
          </span>
          <span class="switcher-group-summary">${complete} / ${total} complete</span>
        </div>
        <div class="switcher-group-items ${isCollapsed ? "hidden" : ""}" id="switcher-items-${survey_no}">`;

    for (const v of filteredVids) {
      const isActive = (v.vid === activeVid && survey_no === activeSurvey);
      const statusClass = _statusClass(v.status);
      const framesStr = v.num_frames != null ? `${v.num_frames} frames` : "— frames";

      html += `
        <div class="switcher-item-row ${isActive ? "switcher-row-active" : ""}"
             onclick="selectSwitcherVid(${survey_no}, '${_escAttr(v.vid)}')"
             title="${isActive ? 'Currently active in 360 viewer' : 'Click to load ' + _escAttr(v.vid)}">
          <div class="switcher-item-left">
            <span class="switcher-item-vid">${_esc(v.vid)}</span>
            ${isActive ? '<span class="active-pill-badge">✓ Active</span>' : ''}
          </div>
          <div class="switcher-item-right">
            <span class="switcher-item-frames">${framesStr}</span>
            <span class="status-badge status-${statusClass}">${_esc(v.status)}</span>
          </div>
        </div>`;
    }

    html += `
        </div>
      </div>`;
  }

  if (matchCount === 0) {
    html = `<div class="survey-empty" style="padding: 24px;">No matching segments found for "<strong>${_esc(query)}</strong>"</div>`;
  }

  listEl.innerHTML = html;

  // Auto-scroll the currently active segment into view
  requestAnimationFrame(() => {
    const activeEl = listEl.querySelector(".switcher-row-active");
    if (activeEl) {
      activeEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
  });
}

async function selectSwitcherVid(surveyNo, vid) {
  closeSurveySwitcher();
  if (vid === window._currentVid && surveyNo === window._currentSurveyNo) {
    return; // Already working on this dataset
  }
  await openSurvey(surveyNo, vid, null);
  toast(`✓ Switched to ${vid}`, "success");
}

// ---------------------------------------------------------------------------
// Theme Management (Light / Dark)
// ---------------------------------------------------------------------------

function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme") || "light";
  const next = current === "dark" ? "light" : "dark";
  setTheme(next);
}

function setTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  try {
    localStorage.setItem("editor-theme", theme);
  } catch (e) {}
  _updateThemeIcons(theme);
}

function _updateThemeIcons(theme) {
  const icon = theme === "dark" ? "☀️" : "🌙";
  const title = theme === "dark" ? "Switch to light mode" : "Switch to dark mode";

  document.querySelectorAll(".theme-icon").forEach(el => {
    el.textContent = icon;
  });

  const btn = document.getElementById("btn-theme-toggle");
  if (btn) {
    btn.title = title;
    btn.setAttribute("aria-label", title);
  }

  document.querySelectorAll(".btn-theme-toggle-sidebar").forEach(el => {
    el.title = title;
    el.setAttribute("aria-label", title);
  });
}
