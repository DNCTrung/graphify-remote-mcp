"use strict";

/* ==========================================================================
   Graphify Remote MCP — Dashboard Client (Offline, Zero-CDN, Vanilla ES)
   ========================================================================== */

const THEME_STORAGE_KEY = "graphify_theme";
const AUTO_REFRESH_STORAGE_KEY = "graphify_auto_refresh";

const GIT_BRANCH_ICON_SVG = `<svg class="octicon octicon-git-branch" viewBox="0 0 16 16" width="14" height="14" fill="currentColor" aria-hidden="true"><path d="M9.5 3.25a2.25 2.25 0 1 1 3 2.122V6A2.5 2.5 0 0 1 10 8.5H6a1 1 0 0 0-1 1v1.128a2.251 2.251 0 1 1-1.5 0V5.372a2.25 2.25 0 1 1 1.5 0v1.836A2.493 2.493 0 0 1 6 7h4a1 1 0 0 0 1-1v-.628A2.25 2.25 0 0 1 9.5 3.25Zm-6 0a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Zm8.25-.75a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5ZM4.25 12a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Z"></path></svg>`;

const CLIENT_META = {
  antigravity: {
    label: "Antigravity",
    pathHint: "~/.gemini/antigravity/mcp_config.json",
  },
  claude: {
    label: "Claude Code",
    pathHint: ".mcp.json (or claude mcp add --transport http)",
  },
  "claude-desktop": {
    label: "Claude Desktop",
    pathHint: "claude_desktop_config.json (via npx mcp-remote)",
  },
  cursor: {
    label: "Cursor",
    pathHint: "~/.cursor/mcp.json or .cursor/mcp.json",
  },
  vscode: {
    label: "VS Code",
    pathHint: ".vscode/mcp.json",
  },
  codex: {
    label: "Codex CLI",
    pathHint: "~/.codex/config.toml",
  },
  gemini: {
    label: "Gemini CLI",
    pathHint: "~/.gemini/settings.json",
  },
  windsurf: {
    label: "Windsurf",
    pathHint: "~/.codeium/windsurf/mcp_config.json",
  },
  opencode: {
    label: "OpenCode",
    pathHint: "opencode.json",
  },
  cline: {
    label: "Cline / Roo / Kilo",
    pathHint: "cline_mcp_settings.json or .kilocode/mcp.json",
  },
};

const state = {
  principal: null,
  status: null,
  tokens: [],
  tokensLoaded: false,
  activeTab: "overview",
  autoRefresh: true,
  refreshTimer: null,
  isRefreshing: false,
  repoFilter: "",
  tokenStatusFilter: "all",
  tokenSearch: "",
  qcClient: "antigravity",
  qcRepo: "",
  qcBranch: "",
  qcToken: "",
  modalDismissible: true,
  modalCleanup: null,
};

/* ==========================================================================
   Security, Encoding & Formatting Helpers
   ========================================================================== */

function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function encodeBranch(branch) {
  return String(branch || "")
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
}

function buildMcpUrl(repo = "", branch = "") {
  const origin = window.location.origin;
  const r = String(repo || "").trim();
  const b = String(branch || "").trim();
  if (!r) return `${origin}/mcp`;
  if (!b) return `${origin}/mcp/r/${encodeURIComponent(r)}`;
  return `${origin}/mcp/r/${encodeURIComponent(r)}/b/${encodeBranch(b)}`;
}

function buildClientConfigText(client, url, token) {
  const safeToken = (token || "").trim() || "YOUR_TOKEN_HERE";
  const headers = { Authorization: `Bearer ${safeToken}` };
  if (client === "codex") {
    return [
      "[mcp_servers.graphify]",
      `url = "${url}"`,
      'bearer_token_env_var = "GRAPHIFY_TOKEN"',
      "# Or inline (keep private):",
      `# http_headers = { Authorization = "Bearer ${safeToken}" }`,
    ].join("\n");
  }
  let obj;
  if (client === "antigravity" || client === "windsurf") {
    obj = {
      mcpServers: {
        "graphify-remote": {
          serverUrl: url,
          headers,
        },
      },
    };
  } else if (client === "vscode") {
    obj = {
      servers: {
        "graphify-remote": {
          type: "http",
          url,
          headers,
        },
      },
    };
  } else if (client === "cursor") {
    obj = {
      mcpServers: {
        "graphify-remote": {
          url,
          headers,
        },
      },
    };
  } else if (client === "claude-desktop") {
    obj = {
      mcpServers: {
        "graphify-remote": {
          command: "npx",
          args: ["-y", "mcp-remote", url, "--header", "Authorization:${AUTH_HEADER}"],
          env: { AUTH_HEADER: `Bearer ${safeToken}` },
        },
      },
    };
  } else if (client === "gemini") {
    obj = {
      mcpServers: {
        "graphify-remote": {
          httpUrl: url,
          headers,
        },
      },
    };
  } else if (client === "opencode") {
    obj = {
      $schema: "https://opencode.ai/config.json",
      mcp: {
        "graphify-remote": {
          type: "remote",
          url,
          headers,
          enabled: true,
        },
      },
    };
  } else if (client === "cline") {
    obj = {
      mcpServers: {
        "graphify-remote": {
          type: "streamableHttp",
          url,
          headers,
        },
      },
    };
  } else {
    // claude
    obj = {
      mcpServers: {
        "graphify-remote": {
          type: "http",
          url,
          headers,
        },
      },
    };
  }
  return JSON.stringify(obj, null, 2);
}

function formatUptime(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const parts = [];
  if (days > 0) parts.push(`${days}d`);
  if (hours > 0 || days > 0) parts.push(`${hours}h`);
  if (minutes > 0 || hours > 0 || days > 0) parts.push(`${minutes}m`);
  if (parts.length === 0) parts.push(`${secs}s`);
  return parts.join(" ");
}

function formatNumber(val) {
  const n = Number(val);
  if (!Number.isFinite(n)) return "0";
  return n.toLocaleString();
}

function formatTimestamp(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso);
  return date.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatRelative(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  const diffSec = Math.round((date.getTime() - Date.now()) / 1000);
  const abs = Math.abs(diffSec);
  let label;
  if (abs < 60) label = `${abs}s`;
  else if (abs < 3600) label = `${Math.floor(abs / 60)}m`;
  else if (abs < 86400) label = `${Math.floor(abs / 3600)}h`;
  else label = `${Math.floor(abs / 86400)}d`;
  return diffSec >= 0 ? `in ${label}` : `${label} ago`;
}

function shortSha(sha) {
  if (!sha) return "—";
  return String(sha).slice(0, 8);
}

function parseAllowedRepos(raw) {
  const cleaned = String(raw || "").trim();
  if (!cleaned || cleaned === "*") return ["*"];
  const parts = cleaned
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  if (parts.length === 0 || parts.includes("*")) return ["*"];
  return Array.from(new Set(parts));
}

function shellQuote(value) {
  const s = String(value);
  if (/^[A-Za-z0-9_./:@-]+$/.test(s)) return s;
  return `"${s.replaceAll("\\", "\\\\").replaceAll('"', '\\"')}"`;
}

function isAdmin() {
  return state.principal?.role === "admin";
}

function canWrite() {
  return state.principal?.role === "write" || state.principal?.role === "admin";
}

function roleBadgeClass(role) {
  if (role === "admin") return "badge-purple";
  if (role === "write") return "badge-primary";
  return "badge-success";
}

function branchStatusBadge(status) {
  const s = String(status || "unknown").toLowerCase();
  if (s === "ready") return { cls: "badge-success", label: "Ready" };
  if (s === "building") return { cls: "badge-warning", label: "Building" };
  if (s === "pending") return { cls: "badge-primary", label: "Pending" };
  if (s === "error") return { cls: "badge-danger", label: "Error" };
  return { cls: "badge-neutral", label: status || "Unknown" };
}

function tokenStatusBadge(status) {
  const s = String(status || "unknown").toLowerCase();
  if (s === "active") return { cls: "badge-success", label: "Active" };
  if (s === "revoked") return { cls: "badge-danger", label: "Revoked" };
  if (s === "expired") return { cls: "badge-neutral", label: "Expired" };
  return { cls: "badge-neutral", label: status || "Unknown" };
}

/* ==========================================================================
   DOM Helpers, Theme, Clipboard & Toasts
   ========================================================================== */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

function applyTheme(theme) {
  const normalized = theme === "light" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", normalized);
  try {
    localStorage.setItem(THEME_STORAGE_KEY, normalized);
  } catch {
    // ignore storage errors
  }
  const label = normalized === "dark" ? "Light Mode" : "Dark Mode";
  const shortLabel = normalized === "dark" ? "Light" : "Dark";
  const loginLbl = $("#login-theme-toggle .theme-label");
  if (loginLbl) loginLbl.textContent = label;
  const headerLbl = $("#theme-toggle .theme-label");
  if (headerLbl) headerLbl.textContent = shortLabel;
}

function toggleTheme() {
  const current = document.documentElement.getAttribute("data-theme") || "dark";
  applyTheme(current === "dark" ? "light" : "dark");
}

function initTheme() {
  let saved = "dark";
  try {
    const raw = localStorage.getItem(THEME_STORAGE_KEY);
    if (raw === "light" || raw === "dark") saved = raw;
  } catch {
    // ignore
  }
  applyTheme(saved);
}

function showToast(message, type = "info") {
  const container = $("#toast-container");
  if (!container) return;
  const toast = document.createElement("div");
  const variant = type === "success" ? "toast-success" : type === "error" ? "toast-error" : "toast-info";
  toast.className = `toast ${variant}`;
  toast.setAttribute("role", type === "error" ? "alert" : "status");

  const textSpan = document.createElement("span");
  textSpan.textContent = String(message);
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost btn-xs";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.textContent = "×";
  closeBtn.addEventListener("click", () => toast.remove());

  toast.appendChild(textSpan);
  toast.appendChild(closeBtn);
  container.appendChild(toast);

  window.setTimeout(() => {
    if (toast.isConnected) toast.remove();
  }, 4000);
}

async function copyText(text, successMsg = "Copied to clipboard") {
  const value = String(text ?? "");
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(value);
      showToast(successMsg, "success");
      return true;
    }
  } catch {
    // fallback below
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = value;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    if (ok) {
      showToast(successMsg, "success");
      return true;
    }
  } catch {
    // ignore
  }
  showToast("Could not copy automatically — please copy manually.", "error");
  return false;
}

/* ==========================================================================
   API Client (CSRF-safe + Same-Origin Credentials)
   ========================================================================== */

class ApiError extends Error {
  constructor(message, status, data = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

async function apiFetch(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = new Headers(options.headers || {});
  const isMutating = method === "POST" || method === "PATCH" || method === "PUT" || method === "DELETE";

  if (isMutating) {
    headers.set("X-Requested-With", "fetch");
  }

  let body = options.body;
  if (body !== undefined && body !== null && typeof body === "object" && !(body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(body);
  }

  const response = await fetch(url, {
    ...options,
    method,
    headers,
    body,
    credentials: "same-origin",
  });

  const contentType = response.headers.get("content-type") || "";
  let data = null;
  if (response.status !== 204) {
    if (contentType.includes("application/json")) {
      try {
        data = await response.json();
      } catch {
        data = null;
      }
    } else {
      data = await response.text();
    }
  }

  if (!response.ok) {
    const detail =
      (data && typeof data === "object" && (data.detail || data.error || data.message)) ||
      (typeof data === "string" && data.trim() && data.trim().slice(0, 300)) ||
      `Request failed (${response.status})`;
    const err = new ApiError(String(detail), response.status, data);
    if (response.status === 401 && !options.ignoreUnauthorized) {
      handleUnauthorized();
    }
    throw err;
  }

  return data;
}

/* ==========================================================================
   Modal System
   ========================================================================== */

function openModal({
  title,
  bodyHtml,
  footerHtml = "",
  large = false,
  dismissible = true,
  onMount = null,
  onClose = null,
}) {
  closeModal(true);
  const root = $("#modal-root");
  const dialog = $("#modal-dialog");
  const titleEl = $("#modal-title");
  const bodyEl = $("#modal-body");
  const footerEl = $("#modal-footer");
  const closeBtn = $("#modal-close");

  state.modalDismissible = dismissible;
  state.modalCleanup = onClose;

  dialog.classList.toggle("modal-lg", Boolean(large));
  titleEl.textContent = title;
  bodyEl.innerHTML = bodyHtml;
  footerEl.innerHTML = footerHtml;
  footerEl.classList.toggle("hidden", !footerHtml);
  closeBtn.classList.toggle("hidden", !dismissible);
  root.classList.remove("hidden");

  if (typeof onMount === "function") {
    onMount({ root, dialog, bodyEl, footerEl });
  }
}

function closeModal(silent = false) {
  const root = $("#modal-root");
  if (!root || root.classList.contains("hidden")) return;
  const cleanup = state.modalCleanup;
  state.modalCleanup = null;
  state.modalDismissible = true;
  root.classList.add("hidden");
  $("#modal-body").innerHTML = "";
  $("#modal-footer").innerHTML = "";
  if (!silent && typeof cleanup === "function") {
    cleanup();
  }
}

function confirmModal({
  title,
  message,
  confirmText = "Confirm",
  danger = false,
  onConfirm,
}) {
  openModal({
    title,
    bodyHtml: `<p class="secondary">${escapeHtml(message)}</p>`,
    footerHtml: `
      <button type="button" class="btn btn-secondary" data-modal-cancel>Cancel</button>
      <button type="button" class="btn ${danger ? "btn-danger-solid" : "btn-primary"}" data-modal-confirm>${escapeHtml(confirmText)}</button>
    `,
    onMount: ({ footerEl }) => {
      $("[data-modal-cancel]", footerEl)?.addEventListener("click", () => closeModal());
      const confirmBtn = $("[data-modal-confirm]", footerEl);
      confirmBtn?.addEventListener("click", async () => {
        confirmBtn.disabled = true;
        try {
          const keepOpen = (await onConfirm()) === false;
          if (!keepOpen) closeModal();
        } catch (err) {
          confirmBtn.disabled = false;
          showToast(err.message || "Action failed", "error");
        }
      });
    },
  });
}

/* ==========================================================================
   Auth & Shell Management
   ========================================================================== */

function showView(view) {
  $("#boot-screen").classList.toggle("hidden", view !== "boot");
  $("#login-view").classList.toggle("hidden", view !== "login");
  $("#app-shell").classList.toggle("hidden", view !== "app");
}

function updateNavCounters() {
  const reposBadge = $("#nav-repos-count");
  if (reposBadge) {
    const repos = state.status?.repos;
    if (Array.isArray(repos)) {
      reposBadge.textContent = String(repos.length);
      reposBadge.classList.remove("hidden");
    } else {
      reposBadge.textContent = "0";
      reposBadge.classList.add("hidden");
    }
  }

  const tokensBadge = $("#nav-tokens-count");
  if (tokensBadge) {
    if (isAdmin() && state.tokensLoaded) {
      tokensBadge.textContent = String(state.tokens.length);
      tokensBadge.classList.remove("hidden");
    } else {
      tokensBadge.textContent = "0";
      tokensBadge.classList.add("hidden");
    }
  }
}

function handleUnauthorized() {
  stopAutoRefresh();
  state.principal = null;
  state.status = null;
  state.tokens = [];
  state.tokensLoaded = false;
  updateNavCounters();
  closeModal(true);
  showView("login");
  const tokenInput = $("#login-token");
  if (tokenInput) tokenInput.focus();
}

function renderPrincipal() {
  const pill = $("#principal-pill");
  if (!pill || !state.principal) return;
  const p = state.principal;
  const name = p.name || p.owner || "Authenticated User";
  const initial = (name.trim().charAt(0) || "U").toUpperCase();
  const owner = p.owner && p.owner !== name ? ` (${p.owner})` : "";
  const role = p.role || "read";
  pill.innerHTML = `
    <span class="principal-avatar" aria-hidden="true">${escapeHtml(initial)}</span>
    <span class="principal-name">${escapeHtml(name)}</span>
    ${owner ? `<span class="muted">${escapeHtml(owner)}</span>` : ""}
    <span class="badge ${roleBadgeClass(role)}">${escapeHtml(role)}</span>
  `;

  const tokensTabBtn = $("#tab-btn-tokens");
  if (tokensTabBtn) {
    tokensTabBtn.classList.toggle("hidden", !isAdmin());
  }
  if (!isAdmin() && state.activeTab === "tokens") {
    switchTab("overview");
  }
  updateNavCounters();
}

async function checkAuth() {
  showView("boot");
  try {
    const me = await apiFetch("/api/v1/auth/me", { ignoreUnauthorized: true });
    state.principal = me;
    enterApp();
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) {
      showView("login");
      $("#login-token")?.focus();
    } else {
      showView("login");
      const errEl = $("#login-error");
      if (errEl) {
        errEl.textContent = `Unable to reach server: ${err.message}`;
        errEl.classList.remove("hidden");
      }
    }
  }
}

function enterApp() {
  renderPrincipal();
  showView("app");
  loadAutoRefreshPref();
  switchTab(state.activeTab || "overview");
  refreshStatus().catch(() => {});
  if (isAdmin()) {
    refreshTokens({ silent: true }).catch(() => {});
  }
  scheduleAutoRefresh();
}

async function handleLoginSubmit(event) {
  event.preventDefault();
  const input = $("#login-token");
  const errEl = $("#login-error");
  const submitBtn = $("#login-submit");
  const token = (input?.value || "").trim();

  errEl.classList.add("hidden");
  errEl.textContent = "";

  if (!token) {
    errEl.textContent = "Please enter your Admin Key or Auth Token.";
    errEl.classList.remove("hidden");
    return;
  }

  submitBtn.disabled = true;
  submitBtn.textContent = "Signing in...";
  try {
    await apiFetch("/api/v1/auth/login", {
      method: "POST",
      body: { token },
      ignoreUnauthorized: true,
    });
    const me = await apiFetch("/api/v1/auth/me", { ignoreUnauthorized: true });
    input.value = "";
    state.principal = me;
    state.activeTab = "overview";
    showToast("Signed in successfully", "success");
    enterApp();
  } catch (err) {
    errEl.textContent = err.status === 401 ? "Invalid or expired token." : err.message || "Sign in failed.";
    errEl.classList.remove("hidden");
  } finally {
    submitBtn.disabled = false;
    submitBtn.textContent = "Sign in";
  }
}

async function handleLogout() {
  try {
    await apiFetch("/api/v1/auth/logout", {
      method: "POST",
      ignoreUnauthorized: true,
    });
  } catch {
    // proceed clearing client state regardless
  }
  handleUnauthorized();
  showToast("Signed out", "info");
}

/* ==========================================================================
   Tabs
   ========================================================================== */

function switchTab(tab) {
  if (tab === "tokens" && !isAdmin()) {
    tab = "overview";
  }
  state.activeTab = tab;

  $$(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });

  $("#panel-overview").classList.toggle("hidden", tab !== "overview");
  $("#panel-repos").classList.toggle("hidden", tab !== "repos");
  $("#panel-tokens").classList.toggle("hidden", tab !== "tokens");
  $("#panel-connect").classList.toggle("hidden", tab !== "connect");

  if (tab === "tokens" && isAdmin() && state.tokens.length === 0) {
    refreshTokens({ silent: true }).catch(() => {});
  }
  if (tab === "connect") {
    populateQuickConnectOptions();
    renderQuickConnect();
  }
}

/* ==========================================================================
   Auto-Refresh Polling
   ========================================================================== */

function loadAutoRefreshPref() {
  try {
    const saved = localStorage.getItem(AUTO_REFRESH_STORAGE_KEY);
    state.autoRefresh = saved === null ? true : saved === "true";
  } catch {
    state.autoRefresh = true;
  }
  const toggle = $("#auto-refresh-toggle");
  if (toggle) toggle.checked = state.autoRefresh;
  updateAutoRefreshLabel();
}

function getBuildCounts(status = state.status) {
  const queue = status?.queue || {};
  const active = Array.isArray(queue.active_builds) ? queue.active_builds : [];
  const pending = Array.isArray(queue.pending_builds) ? queue.pending_builds : [];
  const maxConcurrent = queue.max_concurrent ?? queue.max_concurrent_builds ?? "—";
  return { active, pending, maxConcurrent, totalBusy: active.length + pending.length };
}

function getRefreshIntervalMs() {
  return getBuildCounts().totalBusy > 0 ? 5000 : 15000;
}

function updateAutoRefreshLabel() {
  const lbl = $("#auto-refresh-label");
  if (!lbl) return;
  if (!state.autoRefresh) {
    lbl.textContent = "Auto-refresh (Off)";
    return;
  }
  const secs = Math.round(getRefreshIntervalMs() / 1000);
  lbl.textContent = `Auto-refresh (${secs}s)`;
}

function stopAutoRefresh() {
  if (state.refreshTimer !== null) {
    window.clearTimeout(state.refreshTimer);
    state.refreshTimer = null;
  }
}

function scheduleAutoRefresh() {
  stopAutoRefresh();
  updateAutoRefreshLabel();
  if (!state.autoRefresh || !state.principal) return;
  state.refreshTimer = window.setTimeout(async () => {
    await refreshStatus({ silent: true });
    scheduleAutoRefresh();
  }, getRefreshIntervalMs());
}

/* ==========================================================================
   Tab 1: Overview
   ========================================================================== */

async function refreshStatus({ silent = false } = {}) {
  if (state.isRefreshing) return;
  state.isRefreshing = true;
  const errEl = $("#overview-error");
  try {
    const data = await apiFetch("/api/v1/status");
    state.status = data;
    if (errEl) {
      errEl.classList.add("hidden");
      errEl.textContent = "";
    }
    const versionEl = $("#header-version");
    if (versionEl) {
      versionEl.textContent = data?.version ? `v${data.version}` : "";
    }
    renderOverview();
    renderRepos();
    updateNavCounters();
    populateQuickConnectOptions();
    if (state.activeTab === "connect") {
      renderQuickConnect();
    }
    updateAutoRefreshLabel();
  } catch (err) {
    if (errEl) {
      errEl.textContent = `Failed to load status: ${err.message}`;
      errEl.classList.remove("hidden");
    }
    if (!silent && err.status !== 401) {
      showToast(`Status refresh failed: ${err.message}`, "error");
    }
  } finally {
    state.isRefreshing = false;
  }
}

function computeTotals(status) {
  const repos = Array.isArray(status?.repos) ? status.repos : [];
  let readyBranches = 0;
  let totalBranches = 0;
  let totalNodes = 0;
  let totalEdges = 0;
  let errorBranches = 0;
  for (const repo of repos) {
    const branches = Array.isArray(repo.branches) ? repo.branches : [];
    totalBranches += branches.length;
    for (const b of branches) {
      if (b.status === "ready") readyBranches += 1;
      if (b.status === "error") errorBranches += 1;
      totalNodes += Number(b.node_count || 0);
      totalEdges += Number(b.edge_count || 0);
    }
  }
  return {
    repoCount: repos.length,
    totalBranches,
    readyBranches,
    errorBranches,
    totalNodes,
    totalEdges,
  };
}

function renderOverview() {
  const status = state.status;
  const cardsEl = $("#overview-cards");
  if (!status || !cardsEl) return;

  const healthRaw = status.status || (status.ok === false ? "degraded" : "healthy");
  const isHealthy = String(healthRaw).toLowerCase() === "ok" || String(healthRaw).toLowerCase() === "healthy";
  const version = status.version ? `v${status.version}` : "Unknown";
  const uptime = status.uptime_seconds ?? status.uptime ?? 0;

  const { active, pending, maxConcurrent, totalBusy } = getBuildCounts(status);
  const cache = status.cache || {};
  const cachedCount = cache.cached_count ?? 0;
  const maxContexts = cache.max_contexts ?? "—";

  const totals = computeTotals(status);
  const geminiEnabled = Boolean(status.gemini_enabled ?? status.semantic?.enabled);
  const geminiModel = status.gemini_model ?? status.semantic?.model ?? null;

  const poller = status.poller || {};
  const lastPollAt = poller.last_poll_at ?? status.last_poll_at ?? null;
  const nextPollAt = poller.next_poll_at ?? status.next_poll_at ?? null;
  const pollError = poller.last_error ?? status.poll_last_error ?? null;

  cardsEl.innerHTML = `
    <div class="stat-card">
      <div class="stat-label">
        <span>Server Health</span>
        <span class="badge ${isHealthy ? "badge-success" : "badge-warning"}">
          <span class="badge-dot"></span>${escapeHtml(isHealthy ? "Healthy" : healthRaw)}
        </span>
      </div>
      <div class="stat-value mono">${escapeHtml(version)}</div>
      <div class="stat-meta">Default repo: <span class="mono">${escapeHtml(status.default_repo || "—")}</span></div>
    </div>

    <div class="stat-card">
      <div class="stat-label"><span>Uptime</span></div>
      <div class="stat-value mono">${escapeHtml(formatUptime(uptime))}</div>
      <div class="stat-meta">${escapeHtml(formatNumber(uptime))} seconds elapsed</div>
    </div>

    <div class="stat-card">
      <div class="stat-label">
        <span>Builds</span>
        <span class="badge ${totalBusy > 0 ? "badge-warning" : "badge-neutral"}">
          ${totalBusy > 0 ? "Running" : "Idle"}
        </span>
      </div>
      <div class="stat-value">${escapeHtml(active.length)} <span class="muted" style="font-size:16px;font-weight:500;">/ ${escapeHtml(pending.length)} pending</span></div>
      <div class="stat-meta">Max concurrent: ${escapeHtml(maxConcurrent)}</div>
    </div>

    <div class="stat-card">
      <div class="stat-label"><span>Graph Cache</span></div>
      <div class="stat-value">${escapeHtml(cachedCount)} <span class="muted" style="font-size:16px;font-weight:500;">/ ${escapeHtml(maxContexts)}</span></div>
      <div class="stat-meta">Loaded NetworkX contexts</div>
    </div>

    <div class="stat-card">
      <div class="stat-label"><span>Repos &amp; Branches</span></div>
      <div class="stat-value">${escapeHtml(totals.repoCount)} <span class="muted" style="font-size:16px;font-weight:500;">repos</span></div>
      <div class="stat-meta">${escapeHtml(totals.readyBranches)} / ${escapeHtml(totals.totalBranches)} branches ready${totals.errorBranches > 0 ? ` · <span style="color:var(--fgColor-danger)">${totals.errorBranches} error</span>` : ""}</div>
    </div>

    <div class="stat-card">
      <div class="stat-label"><span>Indexed Graph</span></div>
      <div class="stat-value">${escapeHtml(formatNumber(totals.totalNodes))} <span class="muted" style="font-size:15px;font-weight:500;">nodes</span></div>
      <div class="stat-meta">${escapeHtml(formatNumber(totals.totalEdges))} total edges</div>
    </div>

    <div class="stat-card">
      <div class="stat-label">
        <span>Semantic Extraction</span>
        <span class="badge ${geminiEnabled ? "badge-primary" : "badge-neutral"}">
          ${geminiEnabled ? "Gemini Enabled" : "AST Only"}
        </span>
      </div>
      <div class="stat-value" style="font-size:17px;">${escapeHtml(geminiEnabled ? (geminiModel || "Gemini configured") : "Disabled")}</div>
      <div class="stat-meta">${geminiEnabled ? "Semantic mode available on sync" : "Set GEMINI_API_KEY to enable"}</div>
    </div>

    <div class="stat-card">
      <div class="stat-label">
        <span>Background Poller</span>
        <span class="badge ${pollError ? "badge-danger" : lastPollAt ? "badge-success" : "badge-neutral"}">
          ${pollError ? "Error" : lastPollAt ? "Active" : "Waiting"}
        </span>
      </div>
      <div class="stat-value" style="font-size:16px;">${escapeHtml(nextPollAt ? formatRelative(nextPollAt) || formatTimestamp(nextPollAt) : "—")}</div>
      <div class="stat-meta">Last poll: ${escapeHtml(lastPollAt ? formatTimestamp(lastPollAt) : "Never")}</div>
    </div>
  `;

  // Lower Queue Details Card
  const queueBadge = $("#queue-summary-badge");
  const queueDetails = $("#queue-details");
  if (queueBadge) {
    queueBadge.className = `badge ${totalBusy > 0 ? "badge-warning" : "badge-neutral"}`;
    queueBadge.textContent = `${active.length} active · ${pending.length} pending`;
  }
  if (queueDetails) {
    const renderJob = (job, label, cls) => {
      if (typeof job === "string") {
        return `<div class="build-item"><span class="mono">${escapeHtml(job)}</span><span class="badge ${cls}">${escapeHtml(label)}</span></div>`;
      }
      const repo = job?.repo || "?";
      const branch = job?.branch || "?";
      const started = job?.started_at || job?.enqueued_at || "";
      return `
        <div class="build-item">
          <div>
            <strong class="mono">${escapeHtml(repo)}</strong>
            <span class="muted"> / </span>
            <span class="mono">${escapeHtml(branch)}</span>
            ${started ? `<span class="cell-sub">${escapeHtml(formatRelative(started))}</span>` : ""}
          </div>
          <span class="badge ${cls}">${escapeHtml(label)}</span>
        </div>
      `;
    };
    const items = [
      ...active.map((j) => renderJob(j, "Building", "badge-warning")),
      ...pending.map((j) => renderJob(j, "Pending", "badge-primary")),
    ];
    queueDetails.innerHTML = `
      <div class="kv-list">
        <div class="kv-key">Max Concurrent</div><div class="kv-val mono">${escapeHtml(maxConcurrent)}</div>
        <div class="kv-key">Active Builds</div><div class="kv-val mono">${escapeHtml(active.length)}</div>
        <div class="kv-key">Pending Queue</div><div class="kv-val mono">${escapeHtml(pending.length)}</div>
      </div>
      ${
        items.length > 0
          ? `<div class="build-list">${items.join("")}</div>`
          : `<p class="muted mt-md" style="font-size:12.5px;">No builds currently running or queued.</p>`
      }
    `;
  }

  // Lower Poller & Semantic Card
  const pollerBadge = $("#poller-summary-badge");
  const pollerDetails = $("#poller-details");
  if (pollerBadge) {
    pollerBadge.className = `badge ${pollError ? "badge-danger" : "badge-success"}`;
    pollerBadge.textContent = pollError ? "Last poll failed" : "OK";
  }
  if (pollerDetails) {
    pollerDetails.innerHTML = `
      <div class="kv-list">
        <div class="kv-key">Last Poll</div>
        <div class="kv-val">${escapeHtml(formatTimestamp(lastPollAt))}${lastPollAt ? ` <span class="muted">(${escapeHtml(formatRelative(lastPollAt))})</span>` : ""}</div>
        <div class="kv-key">Next Poll</div>
        <div class="kv-val">${escapeHtml(formatTimestamp(nextPollAt))}${nextPollAt ? ` <span class="muted">(${escapeHtml(formatRelative(nextPollAt))})</span>` : ""}</div>
        <div class="kv-key">Semantic Mode</div>
        <div class="kv-val">${geminiEnabled ? `<span class="badge badge-primary">Enabled</span>${geminiModel ? ` <span class="mono muted">${escapeHtml(geminiModel)}</span>` : ""}` : `<span class="badge badge-neutral">Disabled</span>`}</div>
        <div class="kv-key">Last Poll Error</div>
        <div class="kv-val">${pollError ? `<span style="color:var(--fgColor-danger);word-break:break-word;">${escapeHtml(pollError)}</span>` : `<span class="muted">None</span>`}</div>
      </div>
    `;
  }
}

/* ==========================================================================
   Tab 2: Repositories & Branches
   ========================================================================== */

function renderRepos() {
  const container = $("#repos-container");
  if (!container) return;

  const repos = Array.isArray(state.status?.repos) ? state.status.repos : [];
  if (repos.length === 0) {
    container.innerHTML = `
      <div class="card">
        <div class="empty-state">
          No repositories registered yet. Configure <code>repos.yaml</code> or upload a graph using <code>graphify-remote upload</code>.
        </div>
      </div>
    `;
    return;
  }

  const query = state.repoFilter.trim().toLowerCase();
  const writable = canWrite();
  const htmlParts = [];

  for (const repo of repos) {
    const branches = Array.isArray(repo.branches) ? repo.branches : [];
    const repoMatches =
      !query ||
      String(repo.name || "").toLowerCase().includes(query) ||
      String(repo.url || "").toLowerCase().includes(query) ||
      String(repo.source || "").toLowerCase().includes(query);

    const visibleBranches = repoMatches
      ? branches
      : branches.filter(
          (b) =>
            String(b.branch || "").toLowerCase().includes(query) ||
            String(b.status || "").toLowerCase().includes(query) ||
            String(b.mode || "").toLowerCase().includes(query) ||
            String(b.source || "").toLowerCase().includes(query) ||
            String(b.commit_sha || "").toLowerCase().includes(query)
        );

    if (!repoMatches && visibleBranches.length === 0) continue;

    const patterns = Array.isArray(repo.branch_patterns) ? repo.branch_patterns : [];
    const defaultBranch = repo.default_branch || "main";
    const isGit = String(repo.source || "git").toLowerCase() === "git";

    const rowsHtml =
      visibleBranches.length === 0
        ? `<tr><td colspan="9" class="empty-state" style="padding:22px;">No branches indexed yet for this repository.</td></tr>`
        : visibleBranches
            .map((b) => {
              const st = branchStatusBadge(b.status);
              const isErr = String(b.status || "").toLowerCase() === "error" && Boolean(b.last_error);
              const statusCell = isErr
                ? `<button type="button" class="badge ${st.cls} badge-btn" data-action="show-branch-error" data-repo="${escapeHtml(repo.name)}" data-branch="${escapeHtml(b.branch)}" title="View full error"><span class="badge-dot"></span>${escapeHtml(st.label)}</button>`
                : `<span class="badge ${st.cls}"><span class="badge-dot"></span>${escapeHtml(st.label)}</span>`;

              const mcpUrl = buildMcpUrl(repo.name, b.branch);
              const isDefault = b.branch === defaultBranch;
              const isReady = String(b.status || "").toLowerCase() === "ready";

              return `
                <tr>
                  <td>
                    <span class="branch-name-cell">
                      ${GIT_BRANCH_ICON_SVG}
                      ${escapeHtml(b.branch)}
                      ${isDefault ? `<span class="badge badge-primary" style="font-size:10px;padding:1px 6px;">default</span>` : ""}
                    </span>
                    <span class="cell-sub">${escapeHtml(b.source || repo.source || "—")}${b.mode ? ` · ${escapeHtml(b.mode)}` : ""}</span>
                  </td>
                  <td><span class="prefix-code" title="${escapeHtml(b.commit_sha || "")}">${escapeHtml(shortSha(b.commit_sha))}</span></td>
                  <td>${statusCell}</td>
                  <td class="num-cell">${escapeHtml(formatNumber(b.node_count))}</td>
                  <td class="num-cell">${escapeHtml(formatNumber(b.edge_count))}</td>
                  <td class="num-cell">${escapeHtml(formatNumber(b.community_count))}</td>
                  <td>
                    ${escapeHtml(b.built_at ? formatRelative(b.built_at) : "—")}
                    ${b.built_at ? `<span class="cell-sub">${escapeHtml(formatTimestamp(b.built_at))}</span>` : ""}
                  </td>
                  <td>
                    ${escapeHtml(b.last_queried_at ? formatRelative(b.last_queried_at) : "—")}
                    ${b.last_queried_at ? `<span class="cell-sub">${escapeHtml(formatTimestamp(b.last_queried_at))}</span>` : ""}
                  </td>
                  <td class="col-actions">
                    <div class="row-actions">
                      <button
                        type="button"
                        class="btn btn-secondary btn-xs"
                        data-action="sync-branch"
                        data-repo="${escapeHtml(repo.name)}"
                        data-branch="${escapeHtml(b.branch)}"
                        data-repo-semantic="${repo.semantic ? "1" : "0"}"
                        ${writable ? "" : 'disabled title="Requires write or admin role"'}
                      >Sync</button>
                      <button
                        type="button"
                        class="btn btn-secondary btn-xs"
                        data-action="view-report"
                        data-repo="${escapeHtml(repo.name)}"
                        data-branch="${escapeHtml(b.branch)}"
                        ${isReady ? "" : 'title="Report may not be built yet"'}
                      >Report</button>
                      <button
                        type="button"
                        class="btn btn-secondary btn-xs"
                        data-action="copy-mcp-url"
                        data-url="${escapeHtml(mcpUrl)}"
                      >Copy URL</button>
                      <button
                        type="button"
                        class="btn btn-danger btn-xs"
                        data-action="delete-branch"
                        data-repo="${escapeHtml(repo.name)}"
                        data-branch="${escapeHtml(b.branch)}"
                        ${writable ? "" : 'disabled title="Requires write or admin role"'}
                      >Delete</button>
                    </div>
                  </td>
                </tr>
              `;
            })
            .join("");

    htmlParts.push(`
      <article class="card table-card">
        <div class="card-header repo-card-header">
          <div>
            <div class="repo-title-row">
              <span class="repo-name">${escapeHtml(repo.name)}</span>
              <span class="badge ${isGit ? "badge-primary" : "badge-neutral"}">${escapeHtml(repo.source || "git")}</span>
              ${repo.semantic ? `<span class="badge badge-purple">Semantic</span>` : ""}
              <span class="badge badge-neutral">${escapeHtml(branches.length)} branch${branches.length === 1 ? "" : "es"}</span>
            </div>
            <div class="repo-meta-row">
              ${repo.url ? `<span>URL: <code>${escapeHtml(repo.url)}</code></span>` : ""}
              <span>Default: <code>${escapeHtml(defaultBranch)}</code></span>
              ${patterns.length > 0 ? `<span>Patterns: <code>${escapeHtml(patterns.join(", "))}</code></span>` : ""}
            </div>
          </div>
          <div class="panel-controls">
            <button
              type="button"
              class="btn btn-primary btn-sm"
              data-action="sync-default"
              data-repo="${escapeHtml(repo.name)}"
              data-branch="${escapeHtml(defaultBranch)}"
              ${writable ? "" : 'disabled title="Requires write or admin role"'}
            >Sync Default</button>
          </div>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>Branch</th>
                <th>Commit</th>
                <th>Status</th>
                <th>Nodes</th>
                <th>Edges</th>
                <th>Communities</th>
                <th>Built</th>
                <th>Last Queried</th>
                <th class="col-actions">Actions</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
      </article>
    `);
  }

  container.innerHTML =
    htmlParts.length > 0
      ? htmlParts.join("")
      : `<div class="card"><div class="empty-state">No repositories or branches match "${escapeHtml(state.repoFilter)}".</div></div>`;
}

function findBranchRecord(repoName, branchName) {
  const repos = Array.isArray(state.status?.repos) ? state.status.repos : [];
  const repo = repos.find((r) => r.name === repoName);
  if (!repo || !Array.isArray(repo.branches)) return null;
  return repo.branches.find((b) => b.branch === branchName) || null;
}

function openSyncModal(repo, branch, repoSemanticDefault = false) {
  openModal({
    title: `Sync ${repo} / ${branch}`,
    bodyHtml: `
      <form id="sync-form" class="form-stack">
        <p class="secondary">Queue a background graph sync for <code class="prefix-code">${escapeHtml(repo)}</code> branch <code class="prefix-code">${escapeHtml(branch)}</code>.</p>
        <label class="checkbox-row">
          <input type="checkbox" id="sync-force">
          <span>Force full rebuild (ignore cached commit SHA)</span>
        </label>
        <div class="field">
          <label for="sync-semantic">Semantic Extraction</label>
          <select id="sync-semantic">
            <option value="inherit">Use repo default (${repoSemanticDefault ? "Enabled" : "Disabled"})</option>
            <option value="true">Enable Gemini semantic extraction</option>
            <option value="false">Disable (AST-only build)</option>
          </select>
        </div>
      </form>
    `,
    footerHtml: `
      <button type="button" class="btn btn-secondary" data-modal-cancel>Cancel</button>
      <button type="submit" form="sync-form" class="btn btn-primary" id="sync-submit-btn">Start Sync</button>
    `,
    onMount: ({ footerEl, bodyEl }) => {
      $("[data-modal-cancel]", footerEl)?.addEventListener("click", () => closeModal());
      const form = $("#sync-form", bodyEl);
      form?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const btn = $("#sync-submit-btn", footerEl);
        const force = Boolean($("#sync-force", bodyEl)?.checked);
        const semRaw = $("#sync-semantic", bodyEl)?.value;
        const semantic = semRaw === "true" ? true : semRaw === "false" ? false : null;

        btn.disabled = true;
        btn.textContent = "Queueing...";
        try {
          await apiFetch(`/api/v1/repos/${encodeURIComponent(repo)}/sync`, {
            method: "POST",
            body: { branch, force, semantic, wait: false },
          });
          showToast(`Sync queued for ${repo} / ${branch}`, "success");
          closeModal();
          await refreshStatus({ silent: true });
          scheduleAutoRefresh();
        } catch (err) {
          btn.disabled = false;
          btn.textContent = "Start Sync";
          showToast(`Sync failed: ${err.message}`, "error");
        }
      });
    },
  });
}

async function triggerSyncDefault(repo, branch) {
  try {
    await apiFetch(`/api/v1/repos/${encodeURIComponent(repo)}/sync`, {
      method: "POST",
      body: { branch, force: false, semantic: null, wait: false },
    });
    showToast(`Default sync queued for ${repo} / ${branch}`, "success");
    await refreshStatus({ silent: true });
    scheduleAutoRefresh();
  } catch (err) {
    showToast(`Sync failed: ${err.message}`, "error");
  }
}

async function openReportModal(repo, branch) {
  openModal({
    title: `Graph Report — ${repo} / ${branch}`,
    large: true,
    bodyHtml: `<div class="boot-screen" style="min-height:180px;"><div class="spinner"></div><p class="muted">Loading report...</p></div>`,
    footerHtml: `<button type="button" class="btn btn-secondary" data-modal-cancel>Close</button>`,
    onMount: async ({ bodyEl, footerEl }) => {
      $("[data-modal-cancel]", footerEl)?.addEventListener("click", () => closeModal());
      try {
        const res = await apiFetch(
          `/api/v1/graphs/${encodeURIComponent(repo)}/${encodeBranch(branch)}/report`
        );
        const reportText =
          typeof res === "string"
            ? res
            : res?.report ?? res?.content ?? res?.markdown ?? JSON.stringify(res, null, 2);

        bodyEl.innerHTML = `<pre class="report-content" id="report-pre">${escapeHtml(reportText || "(Empty report)")}</pre>`;
        footerEl.innerHTML = `
          <button type="button" class="btn btn-primary" id="copy-report-btn">Copy Report</button>
          <button type="button" class="btn btn-secondary" data-modal-cancel>Close</button>
        `;
        $("#copy-report-btn", footerEl)?.addEventListener("click", () =>
          copyText(reportText || "", "Report copied to clipboard")
        );
        $("[data-modal-cancel]", footerEl)?.addEventListener("click", () => closeModal());
      } catch (err) {
        bodyEl.innerHTML = `<div class="alert alert-danger">Failed to load report: ${escapeHtml(err.message)}</div>`;
      }
    },
  });
}

function openBranchErrorModal(repo, branch) {
  const rec = findBranchRecord(repo, branch);
  const errorText = rec?.last_error || "No error details available.";
  openModal({
    title: `Build Error — ${repo} / ${branch}`,
    large: true,
    bodyHtml: `
      <p class="secondary" style="margin-bottom:10px;">Last recorded error for this branch build:</p>
      <pre class="report-content" style="color:var(--fgColor-danger);">${escapeHtml(errorText)}</pre>
    `,
    footerHtml: `
      <button type="button" class="btn btn-secondary" id="copy-err-btn">Copy Error</button>
      <button type="button" class="btn btn-primary" data-modal-cancel>Close</button>
    `,
    onMount: ({ footerEl }) => {
      $("#copy-err-btn", footerEl)?.addEventListener("click", () =>
        copyText(errorText, "Error details copied")
      );
      $("[data-modal-cancel]", footerEl)?.addEventListener("click", () => closeModal());
    },
  });
}

/* ==========================================================================
   Tab 3: Auth Tokens (Admin Only)
   ========================================================================== */

async function refreshTokens({ silent = false } = {}) {
  if (!isAdmin()) return;
  const errEl = $("#tokens-error");
  try {
    const data = await apiFetch("/api/v1/tokens");
    const list = Array.isArray(data) ? data : Array.isArray(data?.tokens) ? data.tokens : [];
    state.tokens = list;
    state.tokensLoaded = true;
    if (errEl) {
      errEl.classList.add("hidden");
      errEl.textContent = "";
    }
    updateNavCounters();
    renderTokens();
  } catch (err) {
    if (errEl) {
      errEl.textContent = `Failed to load tokens: ${err.message}`;
      errEl.classList.remove("hidden");
    }
    if (!silent && err.status !== 401) {
      showToast(`Token load failed: ${err.message}`, "error");
    }
  }
}

function renderTokens() {
  const tbody = $("#tokens-tbody");
  const emptyEl = $("#tokens-empty");
  if (!tbody || !emptyEl) return;

  const statusFilter = state.tokenStatusFilter;
  const q = state.tokenSearch.trim().toLowerCase();

  const filtered = state.tokens.filter((t) => {
    const st = String(t.status || "active").toLowerCase();
    if (statusFilter !== "all" && st !== statusFilter) return false;
    if (!q) return true;
    const repos = Array.isArray(t.allowed_repos) ? t.allowed_repos.join(",") : String(t.allowed_repos || "");
    return (
      String(t.name || "").toLowerCase().includes(q) ||
      String(t.owner || "").toLowerCase().includes(q) ||
      String(t.device || "").toLowerCase().includes(q) ||
      String(t.token_prefix || "").toLowerCase().includes(q) ||
      String(t.role || "").toLowerCase().includes(q) ||
      repos.toLowerCase().includes(q)
    );
  });

  if (filtered.length === 0) {
    tbody.innerHTML = "";
    emptyEl.classList.remove("hidden");
    return;
  }

  emptyEl.classList.add("hidden");
  tbody.innerHTML = filtered
    .map((t) => {
      const st = tokenStatusBadge(t.status);
      const repos = Array.isArray(t.allowed_repos) && t.allowed_repos.length > 0 ? t.allowed_repos : ["*"];
      const reposDisplay =
        repos.length === 1 && repos[0] === "*"
          ? `<span class="badge badge-neutral">All (*)</span>`
          : repos.map((r) => `<span class="prefix-code">${escapeHtml(r)}</span>`).join(" ");

      const lastUsedHtml = t.last_used_at
        ? `
          ${escapeHtml(formatRelative(t.last_used_at))}
          <span class="cell-sub">${escapeHtml(formatNumber(t.use_count || 0))} use${t.use_count === 1 ? "" : "s"}${t.last_ip ? ` · ${escapeHtml(t.last_ip)}` : ""}</span>
        `
        : `<span class="muted">Never</span><span class="cell-sub">0 uses</span>`;

      const expiresHtml = t.expires_at
        ? `
          ${escapeHtml(formatTimestamp(t.expires_at))}
          <span class="cell-sub">${escapeHtml(formatRelative(t.expires_at))}</span>
        `
        : `<span class="muted">Never</span>`;

      const isActive = String(t.status || "").toLowerCase() === "active";

      return `
        <tr>
          <td><strong>${escapeHtml(t.name)}</strong></td>
          <td>${escapeHtml(t.owner || "—")}</td>
          <td class="mono" style="font-size:12px;">${escapeHtml(t.device || "—")}</td>
          <td><span class="prefix-code">${escapeHtml(t.token_prefix || "gmcp_...")}</span></td>
          <td><span class="badge ${roleBadgeClass(t.role)}">${escapeHtml(t.role)}</span></td>
          <td><div style="display:flex;flex-wrap:wrap;gap:4px;">${reposDisplay}</div></td>
          <td>${lastUsedHtml}</td>
          <td>${expiresHtml}</td>
          <td><span class="badge ${st.cls}"><span class="badge-dot"></span>${escapeHtml(st.label)}</span></td>
          <td class="col-actions">
            <div class="row-actions">
              <button type="button" class="btn btn-secondary btn-xs" data-token-action="edit" data-token-id="${escapeHtml(t.id)}">Edit</button>
              <button type="button" class="btn btn-secondary btn-xs" data-token-action="rotate" data-token-id="${escapeHtml(t.id)}">Rotate</button>
              ${
                isActive
                  ? `<button type="button" class="btn btn-danger btn-xs" data-token-action="revoke" data-token-id="${escapeHtml(t.id)}">Revoke</button>`
                  : ""
              }
              <button type="button" class="btn btn-danger btn-xs" data-token-action="delete" data-token-id="${escapeHtml(t.id)}">Delete</button>
            </div>
          </td>
        </tr>
      `;
    })
    .join("");
}

function openCreateTokenModal() {
  openModal({
    title: "Create Auth Token",
    bodyHtml: `
      <form id="create-token-form" class="form-stack">
        <div class="field">
          <label for="tok-name">Token Name <span style="color:var(--fgColor-danger);">*</span></label>
          <input id="tok-name" type="text" placeholder="e.g. MacBook Travel" required maxlength="100">
        </div>
        <div class="field-row">
          <div class="field">
            <label for="tok-owner">Owner</label>
            <input id="tok-owner" type="text" placeholder="e.g. Trung" maxlength="100">
          </div>
          <div class="field">
            <label for="tok-device">Device</label>
            <input id="tok-device" type="text" placeholder="e.g. macbook-pro-m3" maxlength="100">
          </div>
        </div>
        <div class="field-row">
          <div class="field">
            <label for="tok-role">Role</label>
            <select id="tok-role">
              <option value="read">read — Query graphs only</option>
              <option value="write">write — Query, sync, upload, delete</option>
              <option value="admin">admin — Full access incl. tokens</option>
            </select>
          </div>
          <div class="field">
            <label for="tok-expires">Expires In</label>
            <select id="tok-expires">
              <option value="">Never</option>
              <option value="7">7 days</option>
              <option value="30">30 days</option>
              <option value="90" selected>90 days</option>
              <option value="365">365 days</option>
            </select>
          </div>
        </div>
        <div class="field">
          <label for="tok-repos">Allowed Repositories</label>
          <input id="tok-repos" type="text" value="*" placeholder="* or repo-a, repo-b">
          <p class="field-hint">Comma-separated repo names, or <code>*</code> for all repositories.</p>
        </div>
      </form>
    `,
    footerHtml: `
      <button type="button" class="btn btn-secondary" data-modal-cancel>Cancel</button>
      <button type="submit" form="create-token-form" class="btn btn-primary" id="tok-create-submit">Create Token</button>
    `,
    onMount: ({ bodyEl, footerEl }) => {
      $("#tok-name", bodyEl)?.focus();
      $("[data-modal-cancel]", footerEl)?.addEventListener("click", () => closeModal());
      $("#create-token-form", bodyEl)?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const name = ($("#tok-name", bodyEl)?.value || "").trim();
        if (!name) {
          showToast("Token name is required.", "error");
          return;
        }
        const owner = ($("#tok-owner", bodyEl)?.value || "").trim();
        const device = ($("#tok-device", bodyEl)?.value || "").trim();
        const role = $("#tok-role", bodyEl)?.value || "read";
        const allowed_repos = parseAllowedRepos($("#tok-repos", bodyEl)?.value);
        const expRaw = $("#tok-expires", bodyEl)?.value;
        const expires_in_days = expRaw ? Number(expRaw) : null;

        const submitBtn = $("#tok-create-submit", footerEl);
        submitBtn.disabled = true;
        submitBtn.textContent = "Creating...";
        try {
          const result = await apiFetch("/api/v1/tokens", {
            method: "POST",
            body: { name, owner, device, role, allowed_repos, expires_in_days },
          });
          await refreshTokens({ silent: true });
          const plaintext = result?.token || "";
          const rec = result?.record || result || { name };
          openTokenRevealModal({
            title: "Token Created — Save It Now",
            token: plaintext,
            recordName: rec.name || name,
          });
        } catch (err) {
          submitBtn.disabled = false;
          submitBtn.textContent = "Create Token";
          showToast(`Create failed: ${err.message}`, "error");
        }
      });
    },
  });
}

function openEditTokenModal(tokenId) {
  const tok = state.tokens.find((t) => t.id === tokenId);
  if (!tok) return;
  const reposValue = Array.isArray(tok.allowed_repos) && tok.allowed_repos.length > 0
    ? tok.allowed_repos.join(", ")
    : "*";

  openModal({
    title: `Edit Token — ${tok.name}`,
    bodyHtml: `
      <form id="edit-token-form" class="form-stack">
        <div class="field">
          <label for="edit-tok-name">Token Name <span style="color:var(--fgColor-danger);">*</span></label>
          <input id="edit-tok-name" type="text" value="${escapeHtml(tok.name)}" required maxlength="100">
        </div>
        <div class="field-row">
          <div class="field">
            <label for="edit-tok-owner">Owner</label>
            <input id="edit-tok-owner" type="text" value="${escapeHtml(tok.owner || "")}" maxlength="100">
          </div>
          <div class="field">
            <label for="edit-tok-device">Device</label>
            <input id="edit-tok-device" type="text" value="${escapeHtml(tok.device || "")}" maxlength="100">
          </div>
        </div>
        <div class="field-row">
          <div class="field">
            <label for="edit-tok-role">Role</label>
            <select id="edit-tok-role">
              <option value="read" ${tok.role === "read" ? "selected" : ""}>read</option>
              <option value="write" ${tok.role === "write" ? "selected" : ""}>write</option>
              <option value="admin" ${tok.role === "admin" ? "selected" : ""}>admin</option>
            </select>
          </div>
          <div class="field">
            <label for="edit-tok-expires">Expiration</label>
            <select id="edit-tok-expires">
              <option value="keep" selected>Keep current (${escapeHtml(tok.expires_at ? formatTimestamp(tok.expires_at) : "Never")})</option>
              <option value="clear">Never (clear expiry)</option>
              <option value="7">Reset to 7 days from now</option>
              <option value="30">Reset to 30 days from now</option>
              <option value="90">Reset to 90 days from now</option>
              <option value="365">Reset to 365 days from now</option>
            </select>
          </div>
        </div>
        <div class="field">
          <label for="edit-tok-repos">Allowed Repositories</label>
          <input id="edit-tok-repos" type="text" value="${escapeHtml(reposValue)}" placeholder="* or repo-a, repo-b">
          <p class="field-hint">Comma-separated repo names, or <code>*</code> for all repositories.</p>
        </div>
      </form>
    `,
    footerHtml: `
      <button type="button" class="btn btn-secondary" data-modal-cancel>Cancel</button>
      <button type="submit" form="edit-token-form" class="btn btn-primary" id="tok-edit-submit">Save Changes</button>
    `,
    onMount: ({ bodyEl, footerEl }) => {
      $("[data-modal-cancel]", footerEl)?.addEventListener("click", () => closeModal());
      $("#edit-token-form", bodyEl)?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const name = ($("#edit-tok-name", bodyEl)?.value || "").trim();
        if (!name) {
          showToast("Token name is required.", "error");
          return;
        }
        const payload = {
          name,
          owner: ($("#edit-tok-owner", bodyEl)?.value || "").trim(),
          device: ($("#edit-tok-device", bodyEl)?.value || "").trim(),
          role: $("#edit-tok-role", bodyEl)?.value || tok.role,
          allowed_repos: parseAllowedRepos($("#edit-tok-repos", bodyEl)?.value),
        };
        const expChoice = $("#edit-tok-expires", bodyEl)?.value;
        if (expChoice === "clear") {
          payload.clear_expiry = true;
        } else if (expChoice && expChoice !== "keep") {
          payload.expires_in_days = Number(expChoice);
        }

        const btn = $("#tok-edit-submit", footerEl);
        btn.disabled = true;
        btn.textContent = "Saving...";
        try {
          await apiFetch(`/api/v1/tokens/${encodeURIComponent(tokenId)}`, {
            method: "PATCH",
            body: payload,
          });
          showToast(`Updated token "${name}"`, "success");
          closeModal();
          await refreshTokens({ silent: true });
        } catch (err) {
          btn.disabled = false;
          btn.textContent = "Save Changes";
          showToast(`Update failed: ${err.message}`, "error");
        }
      });
    },
  });
}

function openTokenRevealModal({ title, token, recordName }) {
  const mcpUrl = `${window.location.origin}/mcp`;
  let selectedClient = "antigravity";

  const renderConfig = () => buildClientConfigText(selectedClient, mcpUrl, token);

  openModal({
    title,
    large: true,
    dismissible: false,
    bodyHtml: `
      <div class="alert alert-warning">
        <strong>Shown only once.</strong> Copy this plaintext token for <strong>${escapeHtml(recordName)}</strong> and store it securely. You will not be able to retrieve it again after closing this dialog.
      </div>
      <div class="field">
        <label>Bearer Token</label>
        <div class="secret-reveal-box">
          <code id="reveal-token-text">${escapeHtml(token)}</code>
          <button type="button" class="btn btn-primary btn-sm" id="reveal-copy-token">Copy Token</button>
        </div>
      </div>
      <div class="field mt-lg">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;margin-bottom:6px;">
          <label style="margin:0;">Ready-to-paste MCP Client Config</label>
          <div class="pill-group" id="reveal-client-tabs">
            <button type="button" class="filter-pill active" data-reveal-client="antigravity">Antigravity</button>
            <button type="button" class="filter-pill" data-reveal-client="claude">Claude Code</button>
            <button type="button" class="filter-pill" data-reveal-client="cursor">Cursor</button>
            <button type="button" class="filter-pill" data-reveal-client="vscode">VS Code</button>
            <button type="button" class="filter-pill" data-reveal-client="codex">Codex</button>
            <button type="button" class="filter-pill" data-reveal-client="gemini">Gemini</button>
          </div>
        </div>
        <p class="field-hint" id="reveal-path-hint">${escapeHtml(CLIENT_META.antigravity.pathHint)}</p>
        <pre class="code-block mt-sm"><code id="reveal-config-code">${escapeHtml(renderConfig())}</code></pre>
      </div>
    `,
    footerHtml: `
      <button type="button" class="btn btn-secondary" id="reveal-copy-config">Copy Config</button>
      <button type="button" class="btn btn-primary" id="reveal-done-btn">I Have Saved This Token</button>
    `,
    onMount: ({ bodyEl, footerEl }) => {
      $("#reveal-copy-token", bodyEl)?.addEventListener("click", () =>
        copyText(token, "Token copied to clipboard")
      );
      $("#reveal-copy-config", footerEl)?.addEventListener("click", () =>
        copyText(renderConfig(), `${CLIENT_META[selectedClient].label} config copied`)
      );
      $("#reveal-done-btn", footerEl)?.addEventListener("click", () => closeModal());

      $$("[data-reveal-client]", bodyEl).forEach((btn) => {
        btn.addEventListener("click", () => {
          selectedClient = btn.dataset.revealClient;
          $$("[data-reveal-client]", bodyEl).forEach((b) =>
            b.classList.toggle("active", b === btn)
          );
          const hint = $("#reveal-path-hint", bodyEl);
          if (hint) hint.textContent = CLIENT_META[selectedClient].pathHint;
          const codeEl = $("#reveal-config-code", bodyEl);
          if (codeEl) codeEl.textContent = renderConfig();
        });
      });
    },
  });
}

/* ==========================================================================
   Tab 4: Quick Connect
   ========================================================================== */

function populateQuickConnectOptions() {
  const repoSelect = $("#qc-repo");
  const branchList = $("#qc-branch-list");
  if (!repoSelect || !branchList) return;

  const repos = Array.isArray(state.status?.repos) ? state.status.repos : [];
  const prevRepo = state.qcRepo || repoSelect.value;

  const options = [`<option value="">Default / Any (use /mcp)</option>`];
  for (const r of repos) {
    const selected = r.name === prevRepo ? " selected" : "";
    options.push(`<option value="${escapeHtml(r.name)}"${selected}>${escapeHtml(r.name)}</option>`);
  }
  repoSelect.innerHTML = options.join("");
  if (prevRepo && !repos.some((r) => r.name === prevRepo)) {
    state.qcRepo = "";
    repoSelect.value = "";
  }

  const activeRepo = repos.find((r) => r.name === repoSelect.value);
  const branches = activeRepo && Array.isArray(activeRepo.branches)
    ? activeRepo.branches.map((b) => b.branch)
    : [];
  branchList.innerHTML = branches.map((b) => `<option value="${escapeHtml(b)}"></option>`).join("");
}

function renderQuickConnect() {
  const url = buildMcpUrl(state.qcRepo, state.qcBranch);
  const token = (state.qcToken || "").trim() || "YOUR_TOKEN_HERE";
  const client = state.qcClient || "antigravity";
  const meta = CLIENT_META[client] || CLIENT_META.antigravity;

  const endpointEl = $("#qc-endpoint-url");
  if (endpointEl) endpointEl.textContent = url;

  const titleEl = $("#qc-config-title");
  if (titleEl) titleEl.textContent = `${meta.label} Configuration`;

  const pathEl = $("#qc-config-path");
  if (pathEl) pathEl.textContent = `Save to ${meta.pathHint}`;

  const jsonOutput = $("#qc-json-output");
  const configText = buildClientConfigText(client, url, token);
  if (jsonOutput) jsonOutput.textContent = configText;

  const cliOutput = $("#qc-cli-output");
  if (cliOutput) {
    const origin = window.location.origin;
    const repoArg = state.qcRepo ? ` --repo ${shellQuote(state.qcRepo)}` : " --repo my-repo";
    const branchArg = state.qcBranch ? ` --branch ${shellQuote(state.qcBranch)}` : " --branch main";

    const rulePlatform = client === "claude-desktop" ? "claude" : client;

    const commands = [
      {
        id: "install",
        title: "Install CLI (uv tool)",
        cmd: 'uv tool install "git+https://github.com/DNCTrung/graphify-remote-mcp.git"',
      },
      {
        id: "rules",
        title: "Install agent rules (replace local graphify update)",
        cmd: `graphify-remote install-rules --platform ${rulePlatform}`,
      },
      {
        id: "upload",
        title: "Upload local graphify-out/",
        cmd: `graphify-remote --url ${shellQuote(origin)} --token ${shellQuote(token)} upload${repoArg}${branchArg}`,
      },
      {
        id: "sync",
        title: "Trigger remote git sync",
        cmd: `graphify-remote --url ${shellQuote(origin)} --token ${shellQuote(token)} sync${repoArg}${branchArg}`,
      },
      {
        id: "status",
        title: "Check server status",
        cmd: `graphify-remote --url ${shellQuote(origin)} --token ${shellQuote(token)} status`,
      },
    ];

    cliOutput.innerHTML = commands
      .map(
        (c) => `
        <div class="cli-card">
          <div class="cli-card-header">
            <span class="cli-card-title">${escapeHtml(c.title)}</span>
            <button type="button" class="btn btn-secondary btn-xs" data-copy-cli="${escapeHtml(c.id)}">Copy</button>
          </div>
          <pre class="cli-cmd" id="cli-cmd-${escapeHtml(c.id)}">${escapeHtml(c.cmd)}</pre>
        </div>
      `
      )
      .join("");

    $$("[data-copy-cli]", cliOutput).forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.copyCli;
        const found = commands.find((x) => x.id === id);
        if (found) copyText(found.cmd, `Copied ${id} command`);
      });
    });
  }
}

/* ==========================================================================
   Event Wiring & Bootstrap
   ========================================================================== */

function bindEvents() {
  // Theme toggles
  $("#login-theme-toggle")?.addEventListener("click", toggleTheme);
  $("#theme-toggle")?.addEventListener("click", toggleTheme);

  // Login form
  $("#login-form")?.addEventListener("submit", handleLoginSubmit);
  $("#toggle-login-secret")?.addEventListener("click", (e) => {
    const input = $("#login-token");
    if (!input) return;
    const isPassword = input.type === "password";
    input.type = isPassword ? "text" : "password";
    e.currentTarget.textContent = isPassword ? "Hide" : "Show";
  });

  // Sign out
  $("#logout-btn")?.addEventListener("click", handleLogout);

  // Tabs
  $$(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  // Overview controls
  $("#refresh-status-btn")?.addEventListener("click", () => {
    refreshStatus().then(() => showToast("Status refreshed", "info")).catch(() => {});
  });
  $("#auto-refresh-toggle")?.addEventListener("change", (e) => {
    state.autoRefresh = Boolean(e.currentTarget.checked);
    try {
      localStorage.setItem(AUTO_REFRESH_STORAGE_KEY, String(state.autoRefresh));
    } catch {
      // ignore
    }
    scheduleAutoRefresh();
  });

  // Repos controls & delegated actions
  $("#repos-refresh-btn")?.addEventListener("click", () => {
    refreshStatus().then(() => showToast("Repositories refreshed", "info")).catch(() => {});
  });
  $("#repo-search")?.addEventListener("input", (e) => {
    state.repoFilter = e.currentTarget.value || "";
    renderRepos();
  });
  $("#repos-container")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const action = btn.dataset.action;
    const repo = btn.dataset.repo;
    const branch = btn.dataset.branch;

    if (action === "sync-default") {
      if (!canWrite()) return;
      triggerSyncDefault(repo, branch);
    } else if (action === "sync-branch") {
      if (!canWrite()) return;
      openSyncModal(repo, branch, btn.dataset.repoSemantic === "1");
    } else if (action === "view-report") {
      openReportModal(repo, branch);
    } else if (action === "copy-mcp-url") {
      copyText(btn.dataset.url || buildMcpUrl(repo, branch), "MCP URL copied");
    } else if (action === "show-branch-error") {
      openBranchErrorModal(repo, branch);
    } else if (action === "delete-branch") {
      if (!canWrite()) return;
      confirmModal({
        title: `Delete ${repo} / ${branch}?`,
        message: `This will remove the indexed graph and metadata for branch "${branch}" in "${repo}". This action cannot be undone.`,
        confirmText: "Delete Branch",
        danger: true,
        onConfirm: async () => {
          await apiFetch(
            `/api/v1/graphs/${encodeURIComponent(repo)}/${encodeBranch(branch)}`,
            { method: "DELETE" }
          );
          showToast(`Deleted ${repo} / ${branch}`, "success");
          await refreshStatus({ silent: true });
        },
      });
    }
  });

  // Tokens controls & delegated actions
  $("#tokens-refresh-btn")?.addEventListener("click", () => {
    refreshTokens().then(() => showToast("Tokens refreshed", "info")).catch(() => {});
  });
  $("#create-token-btn")?.addEventListener("click", openCreateTokenModal);
  $$("[data-token-filter]").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.tokenStatusFilter = pill.dataset.tokenFilter || "all";
      $$("[data-token-filter]").forEach((p) => p.classList.toggle("active", p === pill));
      renderTokens();
    });
  });
  $("#token-search")?.addEventListener("input", (e) => {
    state.tokenSearch = e.currentTarget.value || "";
    renderTokens();
  });
  $("#tokens-tbody")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-token-action]");
    if (!btn) return;
    const action = btn.dataset.tokenAction;
    const tokenId = btn.dataset.tokenId;
    const tok = state.tokens.find((t) => t.id === tokenId);
    if (!tok) return;

    if (action === "edit") {
      openEditTokenModal(tokenId);
    } else if (action === "rotate") {
      confirmModal({
        title: `Rotate Token "${tok.name}"?`,
        message: "The current bearer secret will immediately stop working and a new plaintext token will be shown once.",
        confirmText: "Rotate Token",
        onConfirm: async () => {
          const res = await apiFetch(`/api/v1/tokens/${encodeURIComponent(tokenId)}/rotate`, {
            method: "POST",
          });
          await refreshTokens({ silent: true });
          openTokenRevealModal({
            title: "Token Rotated — Save It Now",
            token: res?.token || "",
            recordName: res?.record?.name || tok.name,
          });
          return false;
        },
      });
    } else if (action === "revoke") {
      confirmModal({
        title: `Revoke Token "${tok.name}"?`,
        message: "Any client using this token will immediately lose access until rotated.",
        confirmText: "Revoke",
        danger: true,
        onConfirm: async () => {
          await apiFetch(`/api/v1/tokens/${encodeURIComponent(tokenId)}/revoke`, {
            method: "POST",
          });
          showToast(`Revoked "${tok.name}"`, "success");
          await refreshTokens({ silent: true });
        },
      });
    } else if (action === "delete") {
      confirmModal({
        title: `Delete Token "${tok.name}"?`,
        message: "Permanently remove this token record and its usage metadata from the database.",
        confirmText: "Delete Token",
        danger: true,
        onConfirm: async () => {
          await apiFetch(`/api/v1/tokens/${encodeURIComponent(tokenId)}`, {
            method: "DELETE",
          });
          showToast(`Deleted "${tok.name}"`, "success");
          await refreshTokens({ silent: true });
        },
      });
    }
  });

  // Quick Connect controls
  $$("[data-qc-client]").forEach((pill) => {
    pill.addEventListener("click", () => {
      state.qcClient = pill.dataset.qcClient || "antigravity";
      $$("[data-qc-client]").forEach((p) => p.classList.toggle("active", p === pill));
      renderQuickConnect();
    });
  });
  $("#qc-repo")?.addEventListener("change", (e) => {
    state.qcRepo = e.currentTarget.value || "";
    populateQuickConnectOptions();
    renderQuickConnect();
  });
  $("#qc-branch")?.addEventListener("input", (e) => {
    state.qcBranch = e.currentTarget.value || "";
    renderQuickConnect();
  });
  $("#qc-token")?.addEventListener("input", (e) => {
    state.qcToken = e.currentTarget.value || "";
    renderQuickConnect();
  });
  $("#qc-copy-url")?.addEventListener("click", () => {
    copyText(buildMcpUrl(state.qcRepo, state.qcBranch), "Endpoint URL copied");
  });
  $("#qc-copy-json")?.addEventListener("click", () => {
    const jsonText = $("#qc-json-output")?.textContent || "";
    copyText(jsonText, `${CLIENT_META[state.qcClient].label} JSON copied`);
  });

  // Modal close handlers
  $("#modal-close")?.addEventListener("click", () => {
    if (state.modalDismissible) closeModal();
  });
  $("#modal-root")?.addEventListener("click", (e) => {
    if (e.target === e.currentTarget && state.modalDismissible) {
      closeModal();
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.modalDismissible && !$("#modal-root").classList.contains("hidden")) {
      closeModal();
    }
  });
}

function init() {
  initTheme();
  bindEvents();
  renderQuickConnect();
  checkAuth();
}

init();
