// SVG charts. One axis per chart, thin marks, hairline grid, hover + keyboard tooltips, and a
// table view supplied by each page. Text uses ink tokens; colour only marks identity or state.
import { h, s, mount, withTooltip, fmtMinutes, fmtInt, fmt1, fmtGB, deviation, TONE_COLOR, VERDICT_TONE, TRUST_TONE, toneIcon, humanBlocker } from "./dom.js";

export const COMPONENTS = [
  { key: "provision_minutes", label: "Provision", color: "var(--s7)", optional: true },
  { key: "queue_minutes", label: "Queue", color: "var(--s1)" },
  { key: "retrieve_minutes", label: "Retrieve", color: "var(--s2)" },
  { key: "transfer_minutes", label: "Transfer", color: "var(--s3)" },
  { key: "restore_minutes", label: "Restore", color: "var(--s4)" },
  { key: "dependency_wait_minutes", label: "Dependency wait", color: "var(--s5)" },
  { key: "startup_minutes", label: "Start-up", color: "var(--s8)", optional: true },
  { key: "validate_minutes", label: "Validate", color: "var(--s6)" },
];

/** Stages worth showing for these plans: optional ones only when some plan uses them. */
export function componentsFor(plans) {
  return COMPONENTS.filter((c) => !c.optional || plans.some((p) => p.rto_breakdown?.[c.key]));
}

/* ---------- plumbing ---------- */

/** A chart host that re-renders at its real width (so text never scales) when the layout changes. */
export function responsive(draw, minWidth = 300) {
  const host = h("div.chart");
  let lastW = 0;
  let first = true;
  const ro = new ResizeObserver((entries) => {
    const w = Math.floor(entries[0].contentRect.width);
    if (w > 0 && Math.abs(w - lastW) > 4) {
      lastW = w;
      mount(host, draw(Math.max(w, minWidth)));
      if (first) {
        // Draw in row by row the first time only; later re-renders (resize) appear at once.
        first = false;
        host.querySelectorAll(".mark").forEach((g, i) => g.style.setProperty("--i", String(Math.min(i, 24))));
        host.classList.add("animate");
        setTimeout(() => host.classList.remove("animate"), 2200);
      }
    }
  });
  ro.observe(host);
  return host;
}

function frame(width, height, label) {
  return s("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-label": label });
}

function hoverGroup(svg, g, title, rows, onClick) {
  g.classList.add("mark");
  withTooltip(g, title, rows, onClick);
  g.addEventListener("pointerenter", () => { svg.classList.add("hovering"); g.classList.add("active"); });
  g.addEventListener("pointerleave", () => { svg.classList.remove("hovering"); g.classList.remove("active"); });
  g.addEventListener("focus", () => { svg.classList.add("hovering"); g.classList.add("active"); });
  g.addEventListener("blur", () => { svg.classList.remove("hovering"); g.classList.remove("active"); });
  return g;
}

export function legend(items) {
  return h("ul.legend", { "aria-label": "Legend" }, items.map((it) =>
    h("li", null, h(`span.${it.kind || "sw"}`, { style: it.style || (it.color ? { background: it.color } : null) }), it.label)));
}

const shortMin = (m) => {
  if (m < 60) return `${Math.round(m)}m`;
  if (m < 2880 || (m % 1440 !== 0 && m < 10080)) return `${fmt1(m / 60)}h`;
  return `${fmt1(m / 1440)}d`;
};

function logScale(d0, d1, r0, r1) {
  const l0 = Math.log10(d0), l1 = Math.log10(d1);
  return (v) => r0 + ((Math.log10(Math.max(v, d0)) - l0) / (l1 - l0 || 1)) * (r1 - r0);
}

const LOG_TICKS = [1, 5, 15, 30, 60, 120, 240, 480, 720, 1440, 2880, 4320, 10080, 20160, 43200, 86400];
function logTicks(d0, d1, max = 8) {
  let t = LOG_TICKS.filter((v) => v >= d0 && v <= d1);
  while (t.length > max) t = t.filter((_, i) => i % 2 === 0);
  return t;
}

const LIN_STEPS = [5, 10, 15, 30, 60, 120, 180, 240, 360, 480, 720, 1440, 2880, 4320, 10080];
function linTicks(max, count = 7) {
  const step = LIN_STEPS.find((st) => max / st <= count) || Math.ceil(max / count);
  const out = [];
  for (let v = 0; v <= max + 0.0001; v += step) out.push(v);
  return out;
}

function truncate(text, px) {
  const maxChars = Math.max(4, Math.floor(px / 6.8));
  return text.length > maxChars ? `${text.slice(0, maxChars - 1)}…` : text;
}

function layoutCols(width) {
  const narrow = width < 560;
  return { narrow, left: narrow ? 74 : 200, right: narrow ? 64 : 150 };
}

function axisTop(svg, ticks, x, top, bottom, fmt) {
  const grid = s("g", { class: "grid" });
  const labels = s("g", { class: "axis" });
  for (const t of ticks) {
    const px = x(t);
    grid.append(s("line", { x1: px, x2: px, y1: top, y2: bottom }));
    labels.append(s("text", { x: px, y: top - 8, "text-anchor": "middle", text: fmt(t) }));
  }
  svg.append(grid, labels);
}

function rowLabel(g, plan, y, cols) {
  const id = s("text", { x: 0, y: y + 4, class: "label-strong", text: plan.workload_id });
  g.append(id);
  if (!cols.narrow) g.append(s("text", { x: 58, y: y + 4, text: truncate(plan.workload_name || "", cols.left - 64) }));
}

function statusGlyph(tone, x, y) {
  const icon = toneIcon(tone);
  icon.setAttribute("x", x);
  icon.setAttribute("y", y - 7);
  icon.setAttribute("width", 14);
  icon.setAttribute("height", 14);
  icon.querySelector("path").style.fill = TONE_COLOR[tone];
  return icon;
}

/* ---------- 1. objective vs estimate (RTO or RPO), log scale ---------- */

export function metricValues(plan, metric) {
  if (metric === "rto") {
    const b = plan.rto_breakdown || {};
    return {
      objective: plan.rto_objective_minutes,
      estimate: plan.verdict === "Blocked" ? null : b.total_minutes,
      p50: b.p50_minutes, p90: b.p90_minutes,
      verdict: plan.rto_verdict,
    };
  }
  return { objective: plan.rpo_objective_minutes, estimate: plan.rpo_estimated_minutes, verdict: plan.rpo_verdict };
}

export function objectiveChart(plans, metric, { onSelect, estimateLabel, objectiveLabel } = {}) {
  const isRto = metric === "rto";
  const name = isRto ? "RTO" : "RPO";
  const rowH = 30;
  return responsive((width) => {
    const cols = layoutCols(width);
    const top = 30, height = top + plans.length * rowH + 8;
    const svg = frame(width, height, `${name} objective versus modelled estimate for ${plans.length} workloads`);
    const vals = plans.flatMap((p) => { const v = metricValues(p, metric); return [v.objective, v.estimate, v.p90, v.p50]; })
      .filter((v) => typeof v === "number" && v > 0);
    const d0 = Math.max(1, Math.min(...vals) * 0.7);
    const d1 = Math.max(d0 * 10, Math.max(...vals) * 1.3);
    const x0 = cols.left, x1 = width - cols.right;
    const x = logScale(d0, d1, x0, x1);
    axisTop(svg, logTicks(d0, d1, cols.narrow ? 4 : 8), x, top, height - 6, shortMin);

    plans.forEach((p, i) => {
      const v = metricValues(p, metric);
      const y = top + i * rowH + rowH / 2;
      const g = s("g");
      g.append(s("rect", { class: "hit", x: 0, y: y - rowH / 2, width, height: rowH }));
      rowLabel(g, p, y, cols);
      const tone = VERDICT_TONE[v.verdict] || "neutral";
      if (v.estimate === null || v.estimate === undefined) {
        g.append(statusGlyph("critical", x0, y), s("text", { x: x0 + 20, y: y + 4, text: truncate(`Blocked: ${p.blocker ? humanBlocker(p.blocker) : "no usable recovery point or target"}`, x1 - x0 - 24) }));
      } else {
        const xo = x(v.objective), xe = x(v.estimate);
        const over = v.estimate > v.objective;
        if (isRto && v.p50 && v.p90) {
          const a = x(Math.min(v.p50, v.p90)), b = x(Math.max(v.p50, v.p90));
          g.append(s("rect", { x: a, y: y - 5, width: Math.max(b - a, 2), height: 10, rx: 4, fill: "var(--s1)", "fill-opacity": 0.28 }));
        }
        g.append(s("line", { x1: Math.min(xo, xe), x2: Math.max(xo, xe), y1: y, y2: y, stroke: over ? "var(--critical)" : "var(--good)", "stroke-width": 2, "stroke-dasharray": over ? null : "4 3" }));
        g.append(s("line", { x1: xo, x2: xo, y1: y - 8, y2: y + 8, stroke: "var(--ink)", "stroke-width": 2 }));
        g.append(s("circle", { cx: xe, cy: y, r: 5.5, fill: "var(--s1)", stroke: "var(--surface)", "stroke-width": 2 }));
      }
      const dev = deviation(v.estimate, v.objective);
      const devText = v.estimate == null ? "Blocked" : cols.narrow ? `${fmt1(dev.ratio)}×` : (dev.over ? `+${fmtMinutes(v.estimate - v.objective)}` : `−${fmtMinutes(v.objective - v.estimate)}`);
      g.append(statusGlyph(tone, x1 + 12, y), s("text", { x: x1 + 30, y: y + 4, class: "label-strong", text: devText }));

      const rows = [
        { label: objectiveLabel || `${name} objective`, value: fmtMinutes(v.objective) },
        { label: estimateLabel || `${name} estimate`, value: v.estimate == null ? "Blocked" : fmtMinutes(v.estimate), color: "var(--s1)" },
      ];
      if (isRto && v.p50 != null) rows.push({ label: "P50 / P90", value: `${fmtMinutes(v.p50)} / ${fmtMinutes(v.p90)}` });
      rows.push({ label: "Deviation", value: dev.text }, { label: "Verdict", value: v.verdict || "—" });
      hoverGroup(svg, g, `${p.workload_id} · ${p.workload_name}`, rows, onSelect ? () => onSelect(p) : null);
      svg.append(g);
    });
    const items = [
      { kind: "tk", label: objectiveLabel || `${name} objective` },
      { kind: "dt", color: "var(--s1)", label: estimateLabel || `Modelled ${name}` },
    ];
    if (isRto) items.push({ kind: "sw", color: "rgba(37,125,224,.28)", label: "P50–P90 range" });
    items.push({ kind: "ln", color: "var(--critical)", label: "Over objective" }, { kind: "ln", color: "var(--good)", label: "Within objective" });
    return h("div", null, legend(items), svg, h("p.small.muted", { text: "Log scale: each gridline step is a multiplier, so minutes and days fit on one axis." }));
  });
}

/* ---------- 2. recovery timeline (Gantt) ---------- */

export function timelineChart(plans, { onSelect } = {}) {
  const sorted = [...plans].sort((a, b) => (a.wave ?? 99) - (b.wave ?? 99) || (a.restore_start_minutes ?? 1e9) - (b.restore_start_minutes ?? 1e9));
  const comps = componentsFor(plans);
  const rowH = 26;
  return responsive((width) => {
    const cols = layoutCols(width);
    cols.right = cols.narrow ? 8 : 24;
    const waves = [...new Set(sorted.map((p) => p.wave ?? "—"))];
    const top = 30;
    const height = top + sorted.length * rowH + waves.length * 22 + 8;
    const svg = frame(width, height, `Recovery timeline for ${sorted.length} workloads`);
    const maxT = Math.max(60, ...sorted.map((p) => Math.max(p.online_minutes || 0, p.rto_objective_minutes || 0)));
    const x0 = cols.left, x1 = width - cols.right;
    const x = (v) => x0 + (v / maxT) * (x1 - x0);
    axisTop(svg, linTicks(maxT, cols.narrow ? 4 : 8), x, top, height - 6, shortMin);

    let y = top;
    let currentWave = null;
    for (const p of sorted) {
      const w = p.wave ?? "—";
      if (w !== currentWave) {
        currentWave = w;
        y += 4;
        svg.append(s("text", { x: 0, y: y + 12, class: "label-strong", text: w === "—" ? "Not scheduled" : `Wave ${w}` }));
        svg.append(s("line", { x1: x0, x2: x1, y1: y + 16, y2: y + 16, stroke: "var(--hairline)" }));
        y += 18;
      }
      const cy = y + rowH / 2;
      const g = s("g");
      g.append(s("rect", { class: "hit", x: 0, y, width, height: rowH }));
      rowLabel(g, p, cy, cols);
      const b = p.rto_breakdown || {};
      const rows = [];
      if (p.verdict === "Blocked" || p.online_minutes == null) {
        g.append(statusGlyph("critical", x0, cy), s("text", { x: x0 + 20, y: cy + 4, text: "Blocked: not scheduled" }));
        rows.push({ label: "Status", value: "Blocked" }, { label: "Reason", value: p.blocker ? humanBlocker(p.blocker) : "No usable recovery point or target" });
      } else {
        let t = 0;
        for (const c of comps) {
          const dur = b[c.key] || 0;
          if (dur > 0) {
            const a = x(t), wpx = Math.max(x(t + dur) - a - 2, 1.5);
            g.append(s("rect", { x: a, y: cy - 7, width: wpx, height: 14, rx: Math.min(3, wpx / 2), fill: c.color }));
          }
          rows.push({ label: c.label, value: fmtMinutes(dur), color: c.color });
          t += dur;
        }
        rows.push({ label: "Online at", value: fmtMinutes(p.online_minutes) }, { label: "RTO objective", value: fmtMinutes(p.rto_objective_minutes) });
      }
      if (p.rto_objective_minutes && p.online_minutes != null) {
        const xo = x(p.rto_objective_minutes);
        g.append(s("line", { x1: xo, x2: xo, y1: cy - 10, y2: cy + 10, stroke: "var(--ink)", "stroke-width": 2 }));
      }
      hoverGroup(svg, g, `${p.workload_id} · ${p.workload_name}`, rows, onSelect ? () => onSelect(p) : null);
      svg.append(g);
      y += rowH;
    }
    return h("div", null,
      legend([...comps.map((c) => ({ color: c.color, label: c.label })), { kind: "tk", label: "RTO objective" }]),
      svg,
      h("p.small.muted", { text: "Minutes from the incident. Data restores share target bandwidth; going online waits for every prerequisite." }));
  });
}

/* ---------- 3. RTO component bar (part-to-whole, HTML) ---------- */

export function componentBar(breakdown) {
  const total = COMPONENTS.reduce((acc, c) => acc + (breakdown?.[c.key] || 0), 0);
  if (!total) return h("p.muted", { text: "No timing: this workload is blocked." });
  const comps = componentsFor([{ rto_breakdown: breakdown }]);
  const bar = h("div.segbar", { role: "img", "aria-label": "RTO component breakdown" });
  for (const c of comps) {
    const v = breakdown[c.key] || 0;
    if (v <= 0) continue;
    const seg = h("div", { style: { background: c.color, flex: `${v} 1 0` } });
    withTooltip(seg, c.label, [{ label: "Minutes", value: fmtMinutes(v) }, { label: "Share", value: `${fmtInt((v / total) * 100)}%` }]);
    bar.append(seg);
  }
  return h("div", null, legend(comps.map((c) => ({ color: c.color, label: `${c.label} ${fmtMinutes(breakdown[c.key] || 0)}` }))), bar);
}

/* ---------- 4. verdict distribution (status colours + icons + labels) ---------- */

export function verdictDistribution(plans) {
  const order = ["Met", "At risk", "Failed", "Blocked"];
  const counts = Object.fromEntries(order.map((v) => [v, plans.filter((p) => p.verdict === v).length]));
  const bar = h("div.segbar", { role: "img", "aria-label": order.map((v) => `${v} ${counts[v]}`).join(", ") });
  for (const v of order) {
    if (!counts[v]) continue;
    const tone = VERDICT_TONE[v];
    const seg = h("div", { style: { background: TONE_COLOR[tone], flex: `${counts[v]} 1 0` }, class: tone === "critical" ? null : "dark-text", text: counts[v] });
    withTooltip(seg, v, [{ label: "Workloads", value: String(counts[v]) }, { label: "Share", value: `${fmtInt((counts[v] / plans.length) * 100)}%` }]);
    bar.append(seg);
  }
  const keys = h("div.row", { style: { "margin-top": "10px" } }, order.map((v) => {
    const tone = VERDICT_TONE[v];
    return h("span.badge", { dataset: { tone } }, toneIcon(tone), `${v} · ${counts[v]}`);
  }));
  return h("div", null, bar, keys);
}

/* ---------- 5. target utilisation ---------- */

export function utilisationList(targets) {
  return h("div.stack", { style: { gap: "14px" } }, targets.map((t) => {
    const pct = t.capacity_utilization_pct ?? 0;
    const level = pct >= 95 ? "critical" : pct >= 80 ? "warning" : null;
    const meter = h("div.meter", { dataset: level ? { level } : {}, role: "meter", "aria-valuenow": fmtInt(pct), "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": `${t.target_name} capacity used` },
      h("span", { style: { width: `${Math.min(100, Math.max(0, pct))}%` } }));
    return h("div", null,
      h("div.row", { style: { "justify-content": "space-between" } },
        h("span", null, h("strong", { text: t.target_name }), " ", h("span.small.muted", { text: `${t.target_type} · ${t.region}` })),
        h("span.small.tnum", { text: `${fmt1(pct)}% capacity${level ? (level === "critical" ? " · at limit" : " · near limit") : ""}` })),
      meter,
      h("p.small.muted", { style: { "margin-top": "4px" }, text: `${t.assigned_workloads?.length || 0} workload(s) · busy ${fmtMinutes(t.busy_minutes)} · ${fmtGB(t.used_by_run_gb)} used of ${fmtGB(t.initial_free_gb)} free · ${fmtInt(t.bandwidth_mbps)} Mbps, ${t.concurrent_recoveries} slot(s)` }));
  }));
}

/* ---------- 6. trust mix per workload (stacked bars) ---------- */

export const TRUST_ORDER = ["Trusted", "Untrusted", "Expired", "Failed", "Corrupted"];

export function trustStack(rows, { onSelect } = {}) {
  // rows: [{workload_id, workload_name, counts: {Trusted: n, ...}}]
  const rowH = 26;
  return responsive((width) => {
    const cols = layoutCols(width);
    cols.right = cols.narrow ? 30 : 48;
    const top = 28, height = top + rows.length * rowH + 6;
    const svg = frame(width, height, "Recovery point trust mix per workload");
    const maxN = Math.max(1, ...rows.map((r) => TRUST_ORDER.reduce((a, k) => a + (r.counts[k] || 0), 0)));
    const x0 = cols.left, x1 = width - cols.right;
    const x = (v) => x0 + (v / maxN) * (x1 - x0);
    const step = maxN <= 10 ? 2 : maxN <= 30 ? 5 : 10;
    const ticks = [];
    for (let v = 0; v <= maxN; v += step) ticks.push(v);
    axisTop(svg, ticks, x, top, height - 4, (v) => String(v));
    rows.forEach((r, i) => {
      const cy = top + i * rowH + rowH / 2;
      const g = s("g");
      g.append(s("rect", { class: "hit", x: 0, y: cy - rowH / 2, width, height: rowH }));
      rowLabel(g, r, cy, cols);
      let acc = 0;
      const tt = [];
      for (const k of TRUST_ORDER) {
        const n = r.counts[k] || 0;
        if (n) {
          const a = x(acc), wpx = Math.max(x(acc + n) - a - 2, 1.5);
          g.append(s("rect", { x: a, y: cy - 7, width: wpx, height: 14, rx: Math.min(3, wpx / 2), fill: TONE_COLOR[TRUST_TONE[k]] }));
        }
        tt.push({ label: k, value: String(n), color: TONE_COLOR[TRUST_TONE[k]] });
        acc += n;
      }
      g.append(s("text", { x: x(acc) + 6, y: cy + 4, class: "label-strong", text: String(acc) }));
      hoverGroup(svg, g, `${r.workload_id} · ${r.workload_name}`, tt, onSelect ? () => onSelect(r) : null);
      svg.append(g);
    });
    return h("div", null,
      h("div.row", { style: { "margin-bottom": "10px" } }, TRUST_ORDER.map((k) => h("span.badge", { dataset: { tone: TRUST_TONE[k] } }, toneIcon(TRUST_TONE[k]), k))),
      svg);
  });
}

/* ---------- 7. dependency graph (layered, prerequisite -> dependent) ---------- */

export function layerGraph(nodes, edges) {
  // nodes: [{id, ...}], edges: [{from (prerequisite), to (dependent)}]
  const ids = new Set(nodes.map((n) => n.id));
  const indeg = new Map([...ids].map((id) => [id, 0]));
  const out = new Map([...ids].map((id) => [id, []]));
  for (const e of edges) {
    if (!ids.has(e.from) || !ids.has(e.to)) continue;
    out.get(e.from).push(e.to);
    indeg.set(e.to, indeg.get(e.to) + 1);
  }
  const level = new Map();
  const queue = [...ids].filter((id) => indeg.get(id) === 0);
  queue.forEach((id) => level.set(id, 0));
  const remaining = new Map(indeg);
  while (queue.length) {
    const id = queue.shift();
    for (const nxt of out.get(id)) {
      level.set(nxt, Math.max(level.get(nxt) ?? 0, level.get(id) + 1));
      remaining.set(nxt, remaining.get(nxt) - 1);
      if (remaining.get(nxt) === 0) queue.push(nxt);
    }
  }
  const inCycle = new Set([...ids].filter((id) => remaining.get(id) > 0));
  const maxLevel = Math.max(0, ...level.values());
  for (const id of inCycle) level.set(id, maxLevel + 1);
  return { level, inCycle };
}

export function dependencyGraph(nodes, edges, { critical = [], cycles = [], onSelect } = {}) {
  const { level, inCycle } = layerGraph(nodes, edges);
  const cycleSet = new Set([...inCycle, ...cycles.flat()]);
  const cpSet = new Set(critical);
  const cpEdges = new Set(critical.slice(1).map((id, i) => `${critical[i]}>${id}`));
  const columns = [];
  for (const n of nodes) {
    const l = level.get(n.id) ?? 0;
    (columns[l] ||= []).push(n);
  }
  columns.forEach((col) => col?.sort((a, b) => (a.tierRank ?? 9) - (b.tierRank ?? 9) || a.id.localeCompare(b.id)));
  const nodeW = 168, nodeH = 42, colGap = 64, rowGap = 12, pad = 8;
  const colCount = columns.length;
  const width = pad * 2 + colCount * nodeW + (colCount - 1) * colGap;
  const maxRows = Math.max(...columns.map((c) => c?.length || 0));
  const height = 28 + maxRows * (nodeH + rowGap) + pad;
  const pos = new Map();
  columns.forEach((col, ci) => (col || []).forEach((n, ri) => pos.set(n.id, { x: pad + ci * (nodeW + colGap), y: 28 + ri * (nodeH + rowGap) })));

  const svg = s("svg", { viewBox: `0 0 ${width} ${height}`, width, height, role: "img", "aria-label": `Dependency graph with ${nodes.length} workloads and ${edges.length} dependencies` });
  columns.forEach((col, ci) => {
    if (!col) return;
    const lastIsCycle = col.every((n) => cycleSet.has(n.id)) && ci === colCount - 1 && inCycle.size;
    svg.append(s("text", { x: pad + ci * (nodeW + colGap), y: 14, class: "label-strong", text: lastIsCycle ? "Cycle (cannot order)" : `Level ${ci + 1}` }));
  });
  const edgeLayer = s("g");
  const nodeLayer = s("g");
  svg.append(edgeLayer, nodeLayer);
  const edgeEls = [];
  for (const e of edges) {
    const a = pos.get(e.from), b = pos.get(e.to);
    if (!a || !b) continue;
    const sx = a.x + nodeW, sy = a.y + nodeH / 2, tx = b.x, ty = b.y + nodeH / 2;
    const back = tx <= sx;
    const d = back
      ? `M${a.x + nodeW / 2},${a.y + nodeH} C${a.x + nodeW / 2},${a.y + nodeH + 40} ${b.x + nodeW / 2},${b.y + nodeH + 40} ${b.x + nodeW / 2},${b.y + nodeH}`
      : `M${sx},${sy} C${sx + colGap / 2},${sy} ${tx - colGap / 2},${ty} ${tx - 6},${ty}`;
    const cls = cpEdges.has(`${e.from}>${e.to}`) ? "graph-edge cp" : cycleSet.has(e.from) && cycleSet.has(e.to) ? "graph-edge cycle" : "graph-edge";
    const path = s("path", { d, class: cls, "marker-end": "url(#arrow)" });
    path.dataset.from = e.from;
    path.dataset.to = e.to;
    edgeLayer.append(path);
    edgeEls.push(path);
  }
  svg.prepend(s("defs", null, s("marker", { id: "arrow", viewBox: "0 0 10 10", refX: 8, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
    s("path", { d: "M0,0 L10,5 L0,10 z", fill: "#9a918a" }))));

  for (const n of nodes) {
    const p = pos.get(n.id);
    const g = s("g", { class: `graph-node${cpSet.has(n.id) ? " cp" : ""}${cycleSet.has(n.id) ? " cycle" : ""}`, transform: `translate(${p.x},${p.y})` });
    g.append(s("rect", { width: nodeW, height: nodeH, rx: 8 }));
    g.append(s("text", { x: 10, y: 17, class: "name", text: `${n.id} · ${truncate(n.name || "", nodeW - 70)}` }));
    g.append(s("text", { x: 10, y: 33, class: "sub", text: n.sub || "" }));
    const neighbours = () => {
      const set = new Set([n.id]);
      for (const el of edgeEls) {
        if (el.dataset.from === n.id) set.add(el.dataset.to);
        if (el.dataset.to === n.id) set.add(el.dataset.from);
      }
      return set;
    };
    withTooltip(g, `${n.id} · ${n.name}`, n.tooltip || [], onSelect ? () => onSelect(n) : null);
    g.addEventListener("pointerenter", () => {
      const keep = neighbours();
      for (const el of edgeEls) el.style.opacity = el.dataset.from === n.id || el.dataset.to === n.id ? "1" : "0.15";
      for (const other of nodeLayer.children) other.style.opacity = keep.has(other.dataset.id) ? "1" : "0.35";
    });
    g.addEventListener("pointerleave", () => {
      for (const el of edgeEls) el.style.opacity = "";
      for (const other of nodeLayer.children) other.style.opacity = "";
    });
    g.dataset.id = n.id;
    g.style.cursor = onSelect ? "pointer" : "default";
    nodeLayer.append(g);
  }
  return h("div.chart.graph-scroll", null, svg);
}

/* ---------- 8. what-if: baseline vs modified RTO per workload ---------- */

export function whatIfDumbbell(deltas, { onSelect } = {}) {
  const rows = deltas.filter((d) => d.baseline_rto_minutes != null || d.modified_rto_minutes != null);
  const rowH = 30;
  return responsive((width) => {
    const cols = layoutCols(width);
    const top = 30, height = top + rows.length * rowH + 8;
    const svg = frame(width, height, "Baseline versus modified RTO per workload");
    const vals = rows.flatMap((d) => [d.baseline_rto_minutes, d.modified_rto_minutes]).filter((v) => v > 0);
    const d0 = Math.max(1, Math.min(...vals) * 0.7);
    const d1 = Math.max(d0 * 10, Math.max(...vals) * 1.3);
    const x0 = cols.left, x1 = width - cols.right;
    const x = logScale(d0, d1, x0, x1);
    axisTop(svg, logTicks(d0, d1, cols.narrow ? 4 : 8), x, top, height - 6, shortMin);
    rows.forEach((d, i) => {
      const cy = top + i * rowH + rowH / 2;
      const g = s("g");
      g.append(s("rect", { class: "hit", x: 0, y: cy - rowH / 2, width, height: rowH }));
      rowLabel(g, d, cy, cols);
      const b = d.baseline_rto_minutes, m = d.modified_rto_minutes;
      if (b != null && m != null) {
        g.append(s("line", { x1: x(b), x2: x(m), y1: cy, y2: cy, stroke: "var(--ink-3)", "stroke-width": 2 }));
      }
      if (b != null) g.append(s("circle", { cx: x(b), cy, r: 5, fill: "var(--surface)", stroke: "var(--ink-2)", "stroke-width": 2 }));
      if (m != null) g.append(s("circle", { cx: x(m), cy, r: 5.5, fill: "var(--s1)", stroke: "var(--surface)", "stroke-width": 2 }));
      const delta = d.rto_delta_minutes;
      const txt = delta == null ? (m == null ? "now blocked" : "now unblocked") : delta === 0 ? "no change" : `${delta < 0 ? "−" : "+"}${fmtMinutes(Math.abs(delta))}`;
      g.append(s("text", { x: x1 + 12, y: cy + 4, class: "label-strong", text: txt }));
      hoverGroup(svg, g, `${d.workload_id} · ${d.workload_name}`, [
        { label: "Baseline RTO", value: b == null ? "Blocked" : fmtMinutes(b) },
        { label: "Modified RTO", value: m == null ? "Blocked" : fmtMinutes(m), color: "var(--s1)" },
        { label: "Change", value: txt },
        { label: "Verdict", value: `${d.baseline_verdict} → ${d.modified_verdict}` },
      ], onSelect ? () => onSelect(d) : null);
      svg.append(g);
    });
    return h("div", null,
      legend([{ kind: "dt", style: { background: "var(--surface)", border: "2px solid var(--ink-2)" }, label: "Baseline" }, { kind: "dt", color: "var(--s1)", label: "Modified" }]),
      svg);
  });
}
