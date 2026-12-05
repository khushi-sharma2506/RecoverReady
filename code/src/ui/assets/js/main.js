// App shell: hash router, identity, live API / audit-chain status, navigation and drawer wiring.
import { api, items } from "./api.js";
import { state, setIdentity, onChange, ROLE_LABEL } from "./state.js";
import { $, $$, h, mount, toast, closeDrawer, errorBox, loadingCard, debounce } from "./dom.js";

const PAGES = {
  overview: () => import("./pages/overview.js"),
  simulate: () => import("./pages/simulate.js"),
  "what-if": () => import("./pages/whatif.js"),
  points: () => import("./pages/points.js"),
  dependencies: () => import("./pages/dependencies.js"),
  restore: () => import("./pages/restore.js"),
  reports: () => import("./pages/reports.js"),
};

let refPromise = null;
/** Reference data shared by every page; fetched once, refreshed on demand. */
export function loadRef(force = false) {
  if (!refPromise || force) {
    refPromise = Promise.all([api.scenarios(), api.workloads(), api.targets(), api.dependencies(), api.roles()])
      .then(([sc, wl, tg, dp, roles]) => {
        state.roles = Object.fromEntries(roles.roles.map((r) => [r.role, new Set(r.permissions)]));
        state.ref = { scenarios: items(sc), workloads: items(wl), targets: items(tg), dependencies: items(dp), fourEyes: roles.four_eyes };
        return state.ref;
      })
      .catch((err) => { refPromise = null; throw err; });
  }
  return refPromise;
}

/* ---------- router ---------- */
let current = { cleanup: null, ctrl: null };

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [path, query = ""] = raw.split("?");
  const name = PAGES[path] ? path : "overview";
  return { name, params: Object.fromEntries(new URLSearchParams(query)) };
}

export function navigate(name, params = {}) {
  const q = new URLSearchParams(params).toString();
  location.hash = `#/${name}${q ? `?${q}` : ""}`;
}

async function route() {
  const { name, params } = parseHash();
  if (typeof current.cleanup === "function") { try { current.cleanup(); } catch (e) { console.error(e); } }
  current.ctrl?.abort();
  const ctrl = new AbortController();
  current = { cleanup: null, ctrl };

  closeDrawer();
  closeNav();
  for (const a of $$("#sidenav a[data-route]")) {
    if (a.dataset.route === name) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  const main = $("#main");
  mount(main, loadingCard(4));
  try {
    const [mod, ref] = await Promise.all([PAGES[name](), loadRef()]);
    if (ctrl.signal.aborted) return;
    mount(main);
    current.cleanup = await mod.render(main, { params, ref, signal: ctrl.signal, navigate, reloadRef: () => loadRef(true) });
    document.title = `${mod.title || "RecoverReady"} · RecoverReady`;
  } catch (err) {
    if (ctrl.signal.aborted || err?.name === "AbortError") return;
    console.error(err);
    mount(main, errorBox(err), h("p.small.muted", { style: { "margin-top": "12px" }, text: "Check the API status in the top bar, then reload the page." }));
  }
  main.focus({ preventScroll: true });
  window.scrollTo({ top: 0 });
}

/* ---------- navigation drawer (small screens) ---------- */
function openNav() {
  $("#sidenav").classList.add("open");
  $(".scrim").hidden = false;
  $(".nav-toggle").setAttribute("aria-expanded", "true");
}
function closeNav() {
  $("#sidenav").classList.remove("open");
  $(".scrim").hidden = true;
  $(".nav-toggle").setAttribute("aria-expanded", "false");
}

/* ---------- live status ---------- */
function setPill(el, stateName, text) {
  el.dataset.state = stateName;
  $(".label", el).textContent = text;
}

async function pollHealth() {
  const pill = $("#api-status");
  try {
    const hres = await api.health({ timeout: 6000 });
    setPill(pill, hres.status === "ok" ? "ok" : "down", hres.status === "ok" ? `API live · ${hres.workloads} workloads` : "API degraded");
    pill.title = `Simulation only: ${hres.simulation_only ? "yes" : "no"} · watermark ${hres.watermark}`;
  } catch {
    setPill(pill, "down", "API unreachable");
  }
}

async function pollAudit() {
  const pill = $("#audit-status");
  try {
    const v = await api.auditVerify({ timeout: 8000 });
    setPill(pill, v.valid ? "ok" : "broken", v.valid ? `Audit chain intact · ${v.checked_entries}` : `Audit chain broken at #${v.broken_at_seq}`);
    pill.title = v.valid ? `Head hash ${String(v.head_hash || "").slice(0, 16)}…` : v.reason || "Verification failed";
  } catch {
    setPill(pill, "checking", "Audit status unknown");
  }
}
export const refreshAuditStatus = pollAudit;

function startPolling() {
  let timers = [];
  const start = () => {
    pollHealth(); pollAudit();
    timers = [setInterval(pollHealth, 15000), setInterval(pollAudit, 30000)];
  };
  const stop = () => { timers.forEach(clearInterval); timers = []; };
  document.addEventListener("visibilitychange", () => (document.hidden ? stop() : start()));
  start();
}

/* ---------- identity ---------- */
function wireIdentity() {
  const actor = $("#actor-input");
  const role = $("#role-select");
  actor.value = state.identity.actor;
  role.value = state.identity.role;
  actor.addEventListener("input", debounce(() => setIdentity({ actor: actor.value }), 400));
  actor.addEventListener("blur", () => { actor.value = state.identity.actor; });
  role.addEventListener("change", () => {
    setIdentity({ role: role.value });
    toast(`Now acting as ${ROLE_LABEL[state.identity.role]}. Actions are re-checked by the server on every call.`);
  });
  // Re-render the current page so role-gated controls update (not on every keystroke of the name).
  let lastRole = state.identity.role;
  onChange((kind) => {
    if (kind === "identity" && state.identity.role !== lastRole) { lastRole = state.identity.role; route(); }
  });
}

/* ---------- boot ---------- */
function boot() {
  $(".nav-toggle").addEventListener("click", () => ($("#sidenav").classList.contains("open") ? closeNav() : openNav()));
  $(".scrim").addEventListener("click", () => { closeDrawer(); closeNav(); });
  $("[data-close-drawer]").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { closeDrawer(); closeNav(); }
  });
  window.addEventListener("hashchange", route);
  wireIdentity();
  startPolling();
  route();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
else boot();
