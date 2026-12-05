// App shell: hash router, identity, live API / audit-chain status, tab bar and drawer wiring.
import { api, items } from "./api.js";
import { state, setPersona, onChange, PERSONAS, currentPersona, isApprover } from "./state.js";
import { $, $$, h, mount, toast, closeDrawer, hideTooltip, errorBox, loadingCard, debounce, reducedMotion } from "./dom.js";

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

/** Routes an Approver does not use; they are hidden from the nav and redirected to Overview. */
const APPROVER_BLOCKED = new Set(["simulate", "what-if", "dependencies"]);
const ROUTE_TITLE = { simulate: "Simulate", "what-if": "What-if lab", dependencies: "Dependencies" };

async function route() {
  const { name, params } = parseHash();
  if (isApprover() && APPROVER_BLOCKED.has(name)) {
    toast(`${ROUTE_TITLE[name]} is not part of the Approver persona. Showing Approvals instead. Switch to Operator to use it.`);
    location.replace("#/overview");
    return; // the hashchange this triggers renders Overview
  }
  if (typeof current.cleanup === "function") { try { current.cleanup(); } catch (e) { console.error(e); } }
  current.ctrl?.abort();
  const ctrl = new AbortController();
  current = { cleanup: null, ctrl };

  closeDrawer();
  hideTooltip();
  for (const a of $$("#tabbar a[data-route]")) {
    if (a.dataset.route === name) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  applyPersonaChrome();
  placeTabInk(true);
  const main = $("#main");
  const samePage = main.dataset.page === name;
  main.dataset.page = name;
  if (!samePage) window.scrollTo({ top: 0 });
  stopReveal();
  mount(main, loadingCard(4));
  try {
    const [mod, ref] = await Promise.all([PAGES[name](), loadRef()]);
    if (ctrl.signal.aborted) return;
    mount(main);
    if (!samePage) enterAnimation(main);
    startReveal(main);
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

/* ---------- tab bar: a sliding underline follows the current page ---------- */
function placeTabInk(scrollIntoView = false) {
  const bar = $("#tabbar");
  const ink = $(".tab-ink", bar);
  const a = $("a[aria-current='page']", bar);
  if (!a || !a.offsetWidth) { ink.style.setProperty("width", "0px"); return; }
  ink.style.setProperty("width", `${a.offsetWidth - 28}px`);
  ink.style.setProperty("transform", `translateX(${a.offsetLeft + 14}px)`);
  if (scrollIntoView && bar.scrollWidth > bar.clientWidth) {
    bar.scrollTo({ left: a.offsetLeft - (bar.clientWidth - a.offsetWidth) / 2 });
  }
}

/** New page: the whole page fades in. The class is dropped afterwards so re-renders inside the page stay still. */
let enterTimer = null;
function enterAnimation(main) {
  main.classList.remove("page-in");
  void main.offsetWidth; // restart the animation
  main.classList.add("page-in");
  clearTimeout(enterTimer);
  enterTimer = setTimeout(() => main.classList.remove("page-in"), 600);
}

/* ---------- scroll reveal: blocks fade and rise in as they come into view ----------
   Content is visible by default. A block is only hidden by this code, in the same task in which it
   is added to the page, and it is always shown again (observer, timer, or on any error). Opacity and
   transform only, no layout shift. Skipped entirely under prefers-reduced-motion. */
const REVEAL_SEL = ".card, .tile, .section-title, .page-head, .verdict-banner, .theatre, .callout, .empty, .chart, .table-wrap";
let revealStop = null;

function stopReveal() {
  if (revealStop) { revealStop(); revealStop = null; }
}

function startReveal(main) {
  stopReveal();
  if (reducedMotion() || !("IntersectionObserver" in window) || !("MutationObserver" in window)) return;
  const born = performance.now();
  const seen = new WeakSet();
  const hidden = new Set();
  const timers = new Set();
  let order = 0;

  const unhide = (el) => {
    hidden.delete(el);
    el.classList.remove("rv", "rv-in");
    el.style.removeProperty("--rv-d");
  };
  const show = (el, delay) => {
    if (!hidden.has(el)) return;
    el.style.setProperty("--rv-d", `${delay}ms`);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (!hidden.has(el)) return;
      el.classList.add("rv-in");
      const t = setTimeout(() => { timers.delete(t); unhide(el); }, 640 + delay + 120);
      timers.add(t);
    }));
  };
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (e.isIntersecting) { io.unobserve(e.target); show(e.target, 0); }
    }
  }, { rootMargin: "0px 0px -6% 0px", threshold: 0.04 });

  const scan = () => {
    try {
      const settling = performance.now() - born < 1400; // the first paint of the page staggers; later updates never blink
      const fresh = [];
      for (const el of main.querySelectorAll(REVEAL_SEL)) {
        if (seen.has(el)) continue;
        seen.add(el);
        if (el.parentElement && el.parentElement.closest(REVEAL_SEL) && main.contains(el.parentElement.closest(REVEAL_SEL))) continue; // outermost block only
        fresh.push(el);
      }
      const vh = window.innerHeight;
      for (const el of fresh) {
        const r = el.getBoundingClientRect();
        const below = r.top >= vh * 0.94;
        if (!below && !settling) continue;
        el.classList.add("rv");
        hidden.add(el);
        if (below) io.observe(el);
        else show(el, Math.min(order++ * 70, 420));
      }
    } catch (err) {
      console.error(err);
      for (const el of [...hidden]) unhide(el);
    }
  };
  const mo = new MutationObserver(scan);
  mo.observe(main, { childList: true, subtree: true });
  scan();
  revealStop = () => {
    mo.disconnect(); io.disconnect();
    timers.forEach(clearTimeout); timers.clear();
    for (const el of [...hidden]) unhide(el);
  };
}

/* ---------- top bar gains a soft shadow once the page has scrolled ---------- */
function watchScroll() {
  const bar = $(".appbar");
  const update = () => bar.classList.toggle("scrolled", window.scrollY > 4);
  window.addEventListener("scroll", update, { passive: true });
  update();
  // Publish the real sticky header height (masthead + tabs + role banner) so scroll-padding and sticky offsets stay correct.
  const root = document.documentElement;
  const measure = () => root.style.setProperty("--appbar-h", `${Math.ceil(bar.getBoundingClientRect().height)}px`);
  measure();
  if (typeof ResizeObserver === "function") new ResizeObserver(measure).observe(bar);
  window.addEventListener("resize", measure);
}

/* ---------- live status ---------- */
/** The pill shows `text` always and `long` (a secondary detail) only where there is room; the title carries both. */
function setPill(el, stateName, text, long) {
  el.dataset.state = stateName;
  const label = $(".label", el);
  label.textContent = text;
  if (long) label.append(h("span.long", { text: long }));
}

async function pollHealth() {
  const pill = $("#api-status");
  try {
    const hres = await api.health({ timeout: 6000 });
    const ok = hres.status === "ok";
    setPill(pill, ok ? "ok" : "down", ok ? "API live" : "API degraded", ok ? `· ${hres.workloads} workloads` : "");
    pill.title = `${ok ? `API live · ${hres.workloads} workloads · ` : "API degraded · "}Simulation only: ${hres.simulation_only ? "yes" : "no"} · watermark ${hres.watermark}`;
  } catch {
    setPill(pill, "down", "API unreachable");
    pill.title = "The API did not answer. Check that the server is running.";
  }
}

async function pollAudit() {
  const pill = $("#audit-status");
  try {
    const v = await api.auditVerify({ timeout: 8000 });
    const n = v.checked_entries;
    setPill(pill, v.valid ? "ok" : "broken", v.valid ? "Audit chain intact" : `Audit chain broken at #${v.broken_at_seq}`, v.valid ? `· ${n} ${n === 1 ? "entry" : "entries"}` : "");
    pill.title = v.valid ? `${n} audit ${n === 1 ? "entry" : "entries"} verified · head hash ${String(v.head_hash || "").slice(0, 16)}…` : v.reason || "Verification failed";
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

/* ---------- persona: header switch, role banner, nav gating ---------- */
const OTHER = { operator: "approver", approver: "operator" };

/** Syncs every persona-dependent piece of chrome with state.persona. Cheap and idempotent. */
function applyPersonaChrome() {
  const p = currentPersona();
  for (const btn of $$("#persona-seg .seg-btn")) {
    const on = btn.dataset.persona === state.persona;
    btn.setAttribute("aria-pressed", String(on));
    btn.classList.toggle("on", on);
  }
  document.body.dataset.persona = p.key;
  for (const a of $$("#tabbar [data-hide-for]")) a.hidden = a.dataset.hideFor === p.key;
  const first = $("#tabbar a[data-route='overview'] .tab-label");
  if (first) first.textContent = p.key === "approver" ? "Approvals" : "Overview";
  const banner = $("#role-banner");
  banner.dataset.persona = p.key;
  const other = PERSONAS[OTHER[p.key]];
  $("#role-banner-chip").textContent = `${p.label} · ${p.actor}`;
  $("#role-banner-text").textContent = p.banner.replace(/^You are acting as w+: /, "");
  const sw = $("#role-banner-switch");
  sw.textContent = `Switch to ${other.label}`;
  sw.setAttribute("aria-label", `Switch persona to ${other.label}`);
}

function wirePersona() {
  for (const btn of $$("#persona-seg .seg-btn")) {
    btn.addEventListener("click", () => switchTo(btn.dataset.persona));
  }
  $("#role-banner-switch").addEventListener("click", () => switchTo(OTHER[state.persona]));
  // Keep the header chip, banner and tabs right even before the first route() finishes; re-render the page on switch.
  onChange((kind) => {
    if (kind !== "persona") return;
    applyPersonaChrome();
    requestAnimationFrame(() => placeTabInk(true));
    if (isApprover() && APPROVER_BLOCKED.has(parseHash().name)) { location.hash = "#/overview"; return; }
    route();
  });
  // Friendly 403 toast (api.js raises the event once per refused call; identical messages within 2s collapse).
  let lastMsg = "", lastAt = 0;
  window.addEventListener("rr:forbidden", (e) => {
    const msg = e.detail?.message || "Not permitted.";
    const now = Date.now();
    if (msg === lastMsg && now - lastAt < 2000) return;
    lastMsg = msg; lastAt = now;
    toast(msg, "error", 6000);
  });
  applyPersonaChrome();
}

function switchTo(key) {
  if (key === state.persona) return;
  setPersona(key);
  toast(`Now acting as ${currentPersona().label} (${currentPersona().actor}). The server re-checks every action.`);
  $(`#persona-seg [data-persona='${key}']`)?.focus({ preventScroll: true });
}

/* ---------- boot ---------- */
function boot() {
  $(".scrim").addEventListener("click", closeDrawer);
  $("[data-close-drawer]").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeDrawer();
  });
  window.addEventListener("resize", debounce(() => placeTabInk(), 120));
  // Web fonts change tab widths once they load: measure again, then let the underline animate from then on.
  const ready = document.fonts?.ready || Promise.resolve();
  ready.then(() => { placeTabInk(true); requestAnimationFrame(() => $(".tab-ink").classList.toggle("no-anim", false)); });
  window.addEventListener("hashchange", route);
  watchScroll();
  wirePersona();
  startPolling();
  route();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
else boot();
