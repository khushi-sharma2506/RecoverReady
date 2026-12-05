// DOM helpers. Every piece of data reaches the page through textContent or attributes; HTML strings are never parsed.

const SVG_NS = "http://www.w3.org/2000/svg";

/** h("div.card#id", {attrs, on: {click}}, ...children) */
export function h(tag, props, ...children) {
  const [name, ...rest] = tag.split(/(?=[.#])/);
  const el = document.createElement(name || "div");
  for (const part of rest) {
    if (part.startsWith(".")) el.classList.add(part.slice(1));
    else if (part.startsWith("#")) el.id = part.slice(1);
  }
  applyProps(el, props);
  append(el, children);
  return el;
}

export function s(tag, props, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  applyProps(el, props, true);
  append(el, children);
  return el;
}

function applyProps(el, props, isSvg = false) {
  if (!props) return;
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "on") {
      for (const [evt, fn] of Object.entries(value)) el.addEventListener(evt, fn);
    } else if (key === "class") {
      for (const c of String(value).split(/\s+/).filter(Boolean)) el.classList.add(c);
    } else if (key === "dataset") {
      Object.assign(el.dataset, value);
    } else if (key === "style" && typeof value === "object") {
      for (const [prop, v] of Object.entries(value)) el.style.setProperty(prop, v); // CSSOM: allowed under CSP
    } else if (key === "text") {
      el.textContent = String(value);
    } else if (!isSvg && key in el && typeof value !== "string") {
      el[key] = value;
    } else {
      el.setAttribute(key, value === true ? "" : String(value));
    }
  }
}

function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

export function mount(el, ...children) {
  clear(el);
  append(el, children);
  return el;
}

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

export function debounce(fn, ms) {
  let t;
  return (...args) => {
    clearTimeout(t);
    t = setTimeout(() => fn(...args), ms);
  };
}

/* ---------- motion ---------- */
export const reducedMotion = () => Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

/**
 * Count a number up from zero into an element (ease-out). The count starts when the element scrolls into view,
 * so numbers further down the page are not spent before anyone sees them. The final value is always written:
 * at once under reduced motion, when the element never becomes visible, or if the observer is unavailable.
 */
export function countUp(el, to, fmt = (n) => fmtInt(n), ms = 1000, delay = 0) {
  if (to === null || to === undefined || !Number.isFinite(to) || reducedMotion()) { el.textContent = fmt(to); return el; }
  el.textContent = fmt(to); // the real value is in place from the start; the animation only dresses it up
  let started = false;
  const run = () => {
    if (started) return;
    started = true;
    el.textContent = fmt(0);
    const t0 = performance.now();
    const tick = (t) => {
      const k = Math.min(1, (t - t0) / ms);
      el.textContent = fmt(k >= 1 ? to : to * (1 - Math.pow(1 - k, 3)));
      if (k < 1 && el.isConnected) requestAnimationFrame(tick);
      else el.textContent = fmt(to);
    };
    requestAnimationFrame(tick);
  };
  const begin = () => { if (delay) setTimeout(run, delay); else run(); };
  if (!("IntersectionObserver" in window)) return el;
  const io = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) { io.disconnect(); begin(); }
  }, { threshold: 0.2 });
  io.observe(el);
  return el;
}

/** Give each element an index (CSS var --i) so stylesheet animations can stagger them. */
export function stagger(nodes, start = 0, prop = "--i") {
  nodes.forEach((n, i) => n && n.style && n.style.setProperty(prop, String(start + i)));
  return nodes;
}

/* ---------- formatting ---------- */
const nf0 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });

export const fmtInt = (n) => (n === null || n === undefined || Number.isNaN(n) ? "—" : nf0.format(n));
export const fmt1 = (n) => (n === null || n === undefined || Number.isNaN(n) ? "—" : nf1.format(n));

/** minutes -> "45 min", "5 h 28 min", "4 d 1 h" */
export function fmtMinutes(min) {
  if (min === null || min === undefined || Number.isNaN(min)) return "—";
  const m = Math.round(min);
  if (Math.abs(m) < 60) return `${m} min`;
  const days = Math.floor(m / 1440);
  const hours = Math.floor((m % 1440) / 60);
  const mins = m % 60;
  if (days) return hours ? `${days} d ${hours} h` : `${days} d`;
  return mins ? `${hours} h ${mins} min` : `${hours} h`;
}

export function fmtGB(gb) {
  if (gb === null || gb === undefined) return "—";
  return gb >= 1000 ? `${fmt1(gb / 1000)} TB` : `${fmtInt(gb)} GB`;
}

export function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  // Non-breaking spaces keep a timestamp on one line inside table cells.
  return `${d.toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" })} UTC`.replace(/ /g, "\u00a0");
}

/** Deviation of an estimate from its objective, as text and direction. */
export function deviation(estimate, objective) {
  if (estimate === null || estimate === undefined || !objective) return { text: "—", over: null, ratio: null };
  const diff = estimate - objective;
  const ratio = estimate / objective;
  const over = diff > 0;
  const text = over
    ? `+${fmtMinutes(diff)} over (${ratio >= 10 ? fmtInt(ratio) : fmt1(ratio)}×)`
    : `${fmtMinutes(-diff)} to spare (${fmtInt(ratio * 100)}% used)`;
  return { text, over, ratio };
}

/* ---------- blocker codes from the engine, in plain words ---------- */
export const BLOCKER_TEXT = {
  NO_IMMUTABLE_POINT: "No immutable copy survives this attack",
  NO_TRUSTED_POINT: "No trusted recovery point",
  NO_ELIGIBLE_TARGET: "No eligible recovery target",
  DEPENDENCY_BLOCKED: "A prerequisite cannot be recovered",
  CIRCULAR_DEPENDENCY: "Circular dependency",
  CAPACITY_SHORTFALL: "Not enough free capacity on any eligible target",
  NO_AVAILABLE_COPY: "No surviving copy of the recovery point",
  NO_CLEAN_ROOM_TARGET: "No clean-room target available",
  NO_RECOVERY_POINTS: "No recovery points exist",
  NO_SLOTS: "No recovery slots available",
  INVALID_BANDWIDTH: "Target bandwidth is zero or invalid",
  COMPUTE_SHORTFALL: "Not enough CPU or memory on any eligible target",
  INFRA_CONFIG_MISSING: "VM or cluster definition was never backed up",
  IMAGE_UNAVAILABLE: "Container image can't be pulled",
  NO_TRUSTED_RECOVERY_CREDENTIAL: "No trusted recovery credential",
  NO_APPROVAL_PATH: "Recovery approvals can't be completed",
};
export const humanBlocker = (code) => (code ? BLOCKER_TEXT[code] || code.replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase()) : "");

/* ---------- status vocabulary (state colours always ship with an icon and a label) ---------- */
export const VERDICT_TONE = { "Met": "good", "At risk": "warning", "Failed": "serious", "Blocked": "critical" };
export const TRUST_TONE = { "Trusted": "good", "Untrusted": "warning", "Expired": "neutral", "Failed": "serious", "Corrupted": "critical" };
export const RESTORE_TONE = { COMPLETED: "good", PENDING_APPROVAL: "warning", REJECTED: "neutral", BLOCKED: "critical", FAILED: "serious" };
export const TONE_COLOR = { good: "var(--good)", warning: "var(--warning)", serious: "var(--serious)", critical: "var(--critical)", neutral: "var(--neutral-state)" };

const ICON_PATHS = {
  good: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1zm3.2 5.3-3.8 4.2a.8.8 0 0 1-1.2 0L4.8 9a.8.8 0 1 1 1.2-1.1l.8.9 3.2-3.5a.8.8 0 1 1 1.2 1z",
  warning: "M8.9 1.6a1 1 0 0 0-1.8 0L.6 13.4A1 1 0 0 0 1.5 15h13a1 1 0 0 0 .9-1.6zM8 5a.8.8 0 0 1 .8.8v3.6a.8.8 0 0 1-1.6 0V5.8A.8.8 0 0 1 8 5zm0 8a1 1 0 1 1 0-2 1 1 0 0 1 0 2z",
  serious: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1zm2.7 8.6a.8.8 0 1 1-1.1 1.1L8 9.1l-1.6 1.6a.8.8 0 1 1-1.1-1.1L6.9 8 5.3 6.4a.8.8 0 1 1 1.1-1.1L8 6.9l1.6-1.6a.8.8 0 1 1 1.1 1.1L9.1 8z",
  critical: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1zM3.5 8a4.5 4.5 0 0 1 7.1-3.7l-6.3 6.3A4.5 4.5 0 0 1 3.5 8zm4.5 4.5a4.5 4.5 0 0 1-2.6-.8l6.3-6.3A4.5 4.5 0 0 1 8 12.5z",
  neutral: "M8 1a7 7 0 1 0 0 14A7 7 0 0 0 8 1zm0 3a.8.8 0 0 1 .8.8v3l2 1.2a.8.8 0 1 1-.8 1.4l-2.4-1.4A.8.8 0 0 1 7.2 8.3V4.8A.8.8 0 0 1 8 4z",
};

export function toneIcon(tone) {
  return s("svg", { viewBox: "0 0 16 16", "aria-hidden": "true" }, s("path", { class: "ic", d: ICON_PATHS[tone] || ICON_PATHS.neutral }));
}

export function badge(label, tone, opts = {}) {
  return h("span.badge", { dataset: { tone: tone || "neutral" }, class: opts.lg ? "lg" : null, title: opts.title || null },
    toneIcon(tone || "neutral"), label);
}

export const verdictBadge = (v, opts) => badge(v || "—", VERDICT_TONE[v] || "neutral", opts);
export const trustBadge = (t, opts) => badge(t || "—", TRUST_TONE[t] || "neutral", opts);
export const restoreBadge = (st, opts) => badge((st || "—").replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase()), RESTORE_TONE[st] || "neutral", opts);

/* ---------- feedback ---------- */
export function toast(message, kind = "info", ms = 4200) {
  const box = $("#toasts");
  const el = h("div.toast", { class: kind === "error" ? "error" : null, role: "status", text: message });
  box.append(el);
  setTimeout(() => el.remove(), ms);
}

export function emptyState(title, body, iconPath = "M4 12h16M12 4v16") {
  return h("div.empty", null,
    s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, s("path", { d: iconPath })),
    h("h3", { text: title }),
    body ? h("p", { text: body }) : null);
}

export function errorBox(err) {
  return h("div.error-box", { role: "alert" }, h("strong", { text: "Something went wrong. " }), err?.message || String(err));
}

export function loadingCard(lines = 3) {
  return h("div.card", { "aria-busy": "true" }, h("div.loading-line"),
    ...Array.from({ length: lines }, (_, i) => h("div.skeleton", { style: { "margin-top": "14px", width: `${90 - i * 18}%` } })));
}

export function callout(text, kind = "", title) {
  const paths = { info: "M12 8h0M11 12h1v5h1", danger: "M12 7v6M12 17h0", "": "M12 7v6M12 17h0" };
  return h("div.callout", { class: kind || null },
    s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, s("circle", { cx: 12, cy: 12, r: 9 }), s("path", { d: paths[kind] ?? paths[""] })),
    h("div", null, title ? h("strong", { text: title + " " }) : null, text));
}

/* ---------- tooltip ---------- */
const tip = () => $("#tooltip");

/** rows: [{label, value, color?}] */
export function showTooltip(evt, title, rows = []) {
  const el = tip();
  mount(el, h("div.tt-title", { text: title }),
    ...rows.map((r) => h("div.tt-row", null,
      h("span.k", null, r.color ? h("i", { style: { background: r.color } }) : null, r.label),
      h("strong", { text: r.value }))));
  el.hidden = false;
  positionTooltip(evt);
}

export function positionTooltip(evt) {
  const el = tip();
  if (el.hidden) return;
  let x, y;
  if (evt && "clientX" in evt && evt.clientX) { x = evt.clientX; y = evt.clientY; } else {
    const r = evt.target.getBoundingClientRect();
    x = r.left + r.width / 2; y = r.top;
  }
  const w = el.offsetWidth, hgt = el.offsetHeight;
  let left = x + 14, top = y + 14;
  if (left + w > window.innerWidth - 8) left = x - w - 14;
  if (top + hgt > window.innerHeight - 8) top = y - hgt - 14;
  el.style.left = `${Math.min(Math.max(8, left), Math.max(8, window.innerWidth - w - 8))}px`;
  el.style.top = `${Math.max(8, top)}px`;
}

export function hideTooltip() { tip().hidden = true; }

/** Attach hover + keyboard-focus tooltip behaviour to an element. */
export function withTooltip(el, title, rows, onClick) {
  el.setAttribute("tabindex", "0");
  el.setAttribute("aria-label", `${title}: ${rows.map((r) => `${r.label} ${r.value}`).join(", ")}`);
  el.addEventListener("pointerenter", (e) => showTooltip(e, title, rows));
  el.addEventListener("pointermove", positionTooltip);
  el.addEventListener("pointerleave", hideTooltip);
  el.addEventListener("focus", (e) => showTooltip(e, title, rows));
  el.addEventListener("blur", hideTooltip);
  if (onClick) {
    el.addEventListener("click", onClick);
    el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onClick(e); } });
  }
  return el;
}

/* ---------- drawer ---------- */
let lastFocus = null;
export function openDrawer(title, ...content) {
  const drawer = $("#drawer");
  lastFocus = document.activeElement;
  $("#drawer-title").textContent = title;
  mount($("#drawer-body"), ...content);
  drawer.classList.add("open");
  drawer.setAttribute("aria-hidden", "false");
  $(".scrim").hidden = false;
  $("[data-close-drawer]", drawer).focus();
}

export function closeDrawer() {
  const drawer = $("#drawer");
  if (!drawer.classList.contains("open")) return;
  drawer.classList.remove("open");
  drawer.setAttribute("aria-hidden", "true");
  $(".scrim").hidden = true;
  if (lastFocus && lastFocus.focus) lastFocus.focus();
}

/** Card with a header, optional tools and a body. */
export function card(title, sub, body, tools) {
  return h("section.card", null,
    h("div.card-head", null,
      h("div", null, h("h2", { text: title }), sub ? h("p.sub", { text: sub }) : null),
      tools ? h("div.card-tools", null, tools) : null),
    body);
}

export function pageHead(eyebrow, title, lede, actions) {
  return h("div.page-head", null,
    h("div", null, h("p.eyebrow", { text: eyebrow }), h("h1", { text: title }), lede ? h("p.lede", { text: lede }) : null),
    actions ? h("div.row", null, actions) : null);
}

/** Two-state "Chart / Table" toggle that swaps a body between two renderers. */
export function chartTableToggle(renderChart, renderTable) {
  const body = h("div");
  let mode = "chart";
  const btnChart = h("button", { type: "button", "aria-pressed": "true", text: "Chart" });
  const btnTable = h("button", { type: "button", "aria-pressed": "false", text: "Table" });
  const draw = () => {
    btnChart.setAttribute("aria-pressed", String(mode === "chart"));
    btnTable.setAttribute("aria-pressed", String(mode === "table"));
    mount(body, mode === "chart" ? renderChart() : renderTable());
  };
  btnChart.addEventListener("click", () => { mode = "chart"; draw(); });
  btnTable.addEventListener("click", () => { mode = "table"; draw(); });
  const toggle = h("div.segmented.view-toggle", { role: "group", "aria-label": "View as" }, btnChart, btnTable);
  draw();
  return { toggle, body, redraw: draw };
}

/**
 * Underline tabs with a sliding indicator. list: [[value, label, count?]]. Arrow keys move between tabs.
 * Returns the tab bar element; onChange(value) is called when the user picks a tab.
 */
export function tabs(list, current, onChange, { label = "Sections" } = {}) {
  const ink = h("span.tabs-ink", { "aria-hidden": "true" });
  const bar = h("div.tabs", { role: "tablist", "aria-label": label });
  let value = current;
  const buttons = list.map(([v, text, count]) => h("button.tabs-btn", {
    type: "button", role: "tab", "aria-selected": String(v === value), tabindex: v === value ? "0" : "-1", dataset: { value: v },
    on: { click: () => select(v, true) },
  }, text, count !== undefined && count !== null ? h("span.count", { text: String(count) }) : null));
  function place() {
    const b = buttons.find((x) => x.dataset.value === value);
    if (!b || !b.offsetWidth) return;
    ink.style.setProperty("width", `${b.offsetWidth - 20}px`);
    ink.style.setProperty("transform", `translateX(${b.offsetLeft + 10}px)`);
  }
  function select(v, fire) {
    value = v;
    for (const b of buttons) {
      const on = b.dataset.value === v;
      b.setAttribute("aria-selected", String(on));
      b.tabIndex = on ? 0 : -1;
    }
    place();
    if (fire) onChange(v);
  }
  bar.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
    const i = buttons.findIndex((b) => b.dataset.value === value);
    const next = buttons[(i + (e.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length];
    next.focus();
    select(next.dataset.value, true);
  });
  bar.append(...buttons, ink);
  new ResizeObserver(place).observe(bar);
  bar.select = (v) => select(v, false);
  return bar;
}

/** Simple data table. columns: [{label, value: row => node|string, num?}] */
export function dataTable(columns, rows, { onRowClick, rowKey, selectedKey, caption } = {}) {
  return h("div.table-wrap", null,
    h("table.data", null,
      caption ? h("caption.sr-only", { text: caption }) : null,
      h("thead", null, h("tr", null, columns.map((c) => h("th", { class: c.num ? "num" : null, scope: "col", text: c.label })))),
      h("tbody", null, rows.map((r) => {
        const tr = h("tr", { class: onRowClick ? "clickable" : null });
        if (rowKey && selectedKey && rowKey(r) === selectedKey) tr.classList.add("selected");
        if (onRowClick) {
          tr.tabIndex = 0;
          tr.addEventListener("click", () => onRowClick(r));
          tr.addEventListener("keydown", (e) => { if (e.key === "Enter") onRowClick(r); });
        }
        for (const c of columns) {
          const v = c.value(r);
          tr.append(h("td", { class: c.num ? "num" : null }, v instanceof Node ? v : String(v ?? "—")));
        }
        return tr;
      }))));
}
