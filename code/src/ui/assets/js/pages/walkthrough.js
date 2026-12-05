// Step-by-step walkthrough of one simulation run. One animated screen per stage of the engine, each tied to
// the report section that records it, ending on the final readiness report with its downloads.
import {
  h, s, mount, badge, verdictBadge, callout, countUp, stagger, withTooltip, hideTooltip, toneIcon, reducedMotion,
  fmtMinutes, fmtInt, fmt1, fmtDate, humanBlocker, VERDICT_TONE, TRUST_TONE, TONE_COLOR,
} from "../dom.js";
import { objectiveChart, timelineChart, componentBar, verdictDistribution, utilisationList, metricValues } from "../charts.js";
import { openPlanDrawer, renderResults, VERDICT_RANK } from "./results.js";
import { sectionByNo, sectionTitle, downloadOptions, reportTabs, reportActions } from "./report-kit.js";

export const STEPS = [
  { key: "incident", label: "Incident", sections: [2, 3] },
  { key: "trust", label: "Backup trust", sections: [5, 6] },
  { key: "targets", label: "Targets", sections: [7] },
  { key: "waves", label: "Dependencies", sections: [8] },
  { key: "schedule", label: "Schedule", sections: [9] },
  { key: "rpo", label: "Data loss", sections: [10] },
  { key: "rto", label: "Recovery time", sections: [11] },
  { key: "fixes", label: "Bottleneck & fixes", sections: [12, 13] },
  { key: "verdict", label: "Verdict", sections: [1] },
  { key: "report", label: "Final report", sections: [] },
];
const REPORT = STEPS.length - 1;
/** Reading time per step: scales with how much text the step shows, kept between 7 and 12 seconds. */
const dwellFor = (chars) => Math.round(Math.min(12000, Math.max(7000, 4500 + chars * 5)));

const svgIcon = (d, cls) => s("svg", { viewBox: "0 0 24 24", "aria-hidden": "true", class: cls || null }, s("path", { d }));
const ICON = {
  play: "M8 5v14l11-7z", pause: "M7 5h3v14H7zM14 5h3v14h-3z", back: "M15 6l-6 6 6 6", next: "M9 6l6 6-6 6", down: "M6 9l6 6 6-6",
  skip: "M5 5v14l9-7zM16 5h3v14h-3z", doc: "M7 3h7l5 5v13H7zM14 3v5h5",
};

/* ---------- small building blocks ---------- */

/** Status glyph coloured by its tone (badges colour theirs through CSS). */
function icon(tone) {
  const el = toneIcon(tone);
  el.querySelector("path").style.setProperty("fill", TONE_COLOR[tone] || TONE_COLOR.neutral);
  return el;
}

function figures(list) {
  return h("dl.figures", null, list.filter(Boolean).map((f) => {
    const dd = h("dd");
    if (typeof f.value === "number" && Number.isFinite(f.value)) dd.append(countUp(h("span"), f.value, f.fmt || ((n) => fmtInt(n)), 1000, 260));
    else { dd.classList.add("txt"); dd.append(String(f.value ?? f.empty ?? "None")); }
    if (f.small) dd.append(h("small", { text: f.small }));
    return h("div", null, h("dt", { text: f.label }), dd);
  }));
}

function shortRule(reason) {
  return String(reason || "").split(";")[0].replace(/^T\d+\s+[A-Z_]+:\s*/, "").trim();
}

function pathOf(ids, minutes) {
  if (!ids?.length) return null;
  const parts = [];
  ids.forEach((id, i) => {
    if (i) parts.push(h("span.arrow", { "aria-hidden": "true", text: "→", style: { "--i": String(i) } }));
    parts.push(h("span.node", { text: id, style: { "--i": String(i) } }));
  });
  return h("div.stack", { style: { gap: "8px" } },
    h("div.path", { role: "img", "aria-label": `Critical path ${ids.join(" then ")}, restore durations summing to ${fmtMinutes(minutes)}` }, parts),
    h("p.small.muted", { text: `Sum of the restore durations along this chain: ${fmtMinutes(minutes)}. This is work along the chain, not the clock time from the incident, because restores overlap.` }));
}

/* ---------- the walkthrough ---------- */

/**
 * result: SimulationResult; rep: report (may be null if it failed to load); ref: reference data.
 * Returns {el, cleanup}.
 */
export function walkthrough(result, rep, { ref, navigate, elapsedMs, stored = false, startAt = 0, onReplay, onNew, actions = [] } = {}) {
  const plans = result.workload_plans || [];
  const onSelect = (p) => openPlanDrawer(p, result);
  const scenario = ref.scenarios.find((x) => x.scenario_id === result.scenario_id) || sectionByNo(rep, 2)?.[1] || {};
  const affected = new Set(plans.map((p) => p.workload_id));
  let index = Math.min(Math.max(0, startAt), REPORT);
  let reportSection = null;
  let playing = startAt === 0 && !reducedMotion();
  let timer = null;
  let eta = null;
  let dueAt = 0;
  const root = document.documentElement;
  const appbar = document.querySelector(".appbar");

  /* ---- chrome ---- */
  const rail = h("div.rail", { role: "tablist", "aria-label": "Walkthrough steps" });
  rail.style.setProperty("--dwell", "8000ms");
  const railButtons = STEPS.map((st, i) => h("button", { type: "button", role: "tab", on: { click: () => { pause(); go(i); } } },
    h("span.fill", { "aria-hidden": "true" }),
    h("span.n", { text: String(i + 1).padStart(2, "0") }),
    h("span.t", { text: st.label })));
  rail.append(...railButtons);

  const playBtn = h("button.btn.sm", { type: "button", on: { click: () => (playing ? pause() : play()) } });
  const skipBtn = h("button.btn.sm.ghost", { type: "button", on: { click: () => { pause(); go(REPORT); } } }, svgIcon(ICON.skip, "fill"), "Skip to report");
  const backBtn = h("button.btn", { type: "button", on: { click: () => { pause(); go(index - 1); } } }, svgIcon(ICON.back), "Back");
  const nextBtn = h("button.btn.primary", { type: "button", on: { click: () => { pause(); if (index === REPORT) onNew?.(); else go(index + 1); } } });
  const counter = h("span.small.muted.counter");
  const stage = h("div.stage");
  const cueLabel = h("span.cue-label");
  const cue = h("button.scroll-cue", { type: "button", on: { click: () => { pause(); go(index + 1, { focus: true }); } } },
    cueLabel, svgIcon(ICON.down, "chev"));
  const stageWrap = h("div.stage-wrap", null, stage, cue);
  const announce = h("p.sr-only", { role: "status", "aria-live": "polite", "aria-atomic": "true" });
  stage.addEventListener("click", (e) => { if (playing && e.target.isConnected && e.target.closest("button, a, .mark, tr, [tabindex]")) pause(); });

  const head = h("div.theatre-head", null,
    h("div.title", null,
      h("strong", { text: result.scenario_name }),
      h("span.mono", { text: result.simulation_id }),
      h("span", { text: stored ? "Stored run, replayed" : elapsedMs != null ? `Simulated in ${fmtInt(elapsedMs)} ms · saved and audited` : "Saved and audited" })),
    h("div.row.head-actions", { style: { gap: "6px" } }, actions, playBtn, skipBtn));
  const foot = h("div.theatre-foot", null, backBtn,
    h("span.row", { style: { gap: "8px" } }, counter, h("span.small.muted.etatext"), h("span.small.muted.kbd-hint", null, h("span.kbd", { text: "←" }), " ", h("span.kbd", { text: "→" }), " to move")),
    nextBtn);
  const el = h("section.theatre", { "aria-label": `Walkthrough of ${result.scenario_name}` }, announce, head, rail, stageWrap, foot);

  /* ---- navigation ---- */
  const etaText = foot.querySelector(".etatext");
  const stopEta = () => { clearInterval(eta); eta = null; etaText.textContent = ""; };
  function setPlayButton() {
    mount(playBtn, svgIcon(playing ? ICON.pause : ICON.play, "fill"), playing ? "Pause" : "Auto-play");
    playBtn.setAttribute("aria-pressed", String(playing));
    rail.classList.toggle("playing", playing && index < REPORT);
  }
  function schedule() {
    clearTimeout(timer);
    stopEta();
    if (!playing || index >= REPORT) return;
    const dwell = dwellFor(stage.textContent.length);
    rail.style.setProperty("--dwell", `${dwell}ms`);
    dueAt = Date.now() + dwell;
    timer = setTimeout(() => go(index + 1), dwell);
    const paint = () => { etaText.textContent = `· next in ${Math.max(0, Math.ceil((dueAt - Date.now()) / 1000))}s`; };
    paint();
    eta = setInterval(paint, 500);
  }
  function restartBar() {
    const fill = railButtons[Math.max(0, index)].querySelector(".fill");
    fill.style.setProperty("animation", "none");
    void fill.offsetWidth;
    fill.style.removeProperty("animation");
  }
  function play() {
    if (index >= REPORT) index = -1;
    playing = true;
    setPlayButton();
    if (index < 0) go(0);
    else { restartBar(); schedule(); }
  }
  function pause() { playing = false; clearTimeout(timer); stopEta(); setPlayButton(); }

  /* The page itself never scrolls while a slide is showing: the step panel fills what is left under the header. */
  const tabbar = document.querySelector(".tabbar");
  const isSticky = (n) => !!n && getComputedStyle(n).position === "sticky";
  /** Height of whatever header stays pinned to the top (the whole app bar on desktop, only the tab row on phones). */
  function chromeBottom() {
    if (isSticky(appbar) && appbar.getBoundingClientRect().height > 0) return appbar.getBoundingClientRect().height;
    if (isSticky(tabbar)) return tabbar.getBoundingClientRect().height;
    return 0;
  }
  function fitStage() {
    const top = Math.round(chromeBottom());
    el.style.setProperty("--sim-top", `${top}px`);
    return top;
  }
  function alignToViewport(smooth) {
    const top = fitStage();
    const delta = el.getBoundingClientRect().top - top - 8;
    if (Math.abs(delta) > 1) window.scrollTo({ top: window.scrollY + delta, behavior: smooth && !reducedMotion() ? "smooth" : "auto" });
  }
  const ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => { if (index < REPORT) fitStage(); }) : null;
  if (appbar) ro?.observe(appbar);
  const onResize = () => { if (index < REPORT) { fitStage(); alignToViewport(false); } };
  window.addEventListener("resize", onResize);

  /* fade + scrollbar affordance on any panel that can scroll */
  function updateFade(panel) {
    const more = scrollable(panel);
    const up = more && panel.scrollTop > 2;
    const down = more && panel.scrollTop + panel.clientHeight < panel.scrollHeight - 2;
    panel.dataset.more = up && down ? "both" : up ? "up" : down ? "down" : "none";
  }
  const fadeRo = typeof ResizeObserver === "function" ? new ResizeObserver((entries) => entries.forEach((en) => updateFade(en.target.closest("[data-fade]") || en.target))) : null;
  const panelScroll = (e) => updateFade(e.currentTarget);
  function watchPanels() {
    fadeRo?.disconnect();
    stage.querySelectorAll(".scene, .scene-copy, .scene-evidence").forEach((p) => {
      p.dataset.fade = "";
      p.addEventListener("scroll", panelScroll, { passive: true });
      fadeRo?.observe(p);
      for (const c of p.children) fadeRo?.observe(c);
      updateFade(p);
    });
  }

  function go(i, opts = {}) {
    if (i < 0 || i > REPORT) return;
    const dir = i < index ? "back" : "forward";
    index = i;
    if (opts.section) reportSection = opts.section;
    stage.dataset.dir = dir;
    railButtons.forEach((b, k) => {
      b.dataset.state = k < i ? "done" : k === i ? "current" : "todo";
      b.setAttribute("aria-selected", String(k === i));
    });
    restartBar();

    backBtn.disabled = i === 0;
    mount(nextBtn, i === REPORT - 1 ? "Open the report" : i === REPORT ? "Run another scenario" : `Next: ${STEPS[i + 1].label}`, svgIcon(ICON.next));
    counter.textContent = `Step ${i + 1} of ${STEPS.length}`;
    if (i === REPORT) { playing = false; clearTimeout(timer); stopEta(); }
    setPlayButton();
    hideTooltip();
    const slide = i < REPORT;
    stage.classList.toggle("flush", i === REPORT);
    el.classList.toggle("slides", slide);
    root.classList.toggle("sim-slides", slide);
    cue.hidden = !slide;
    if (slide) cueLabel.textContent = `Next: ${STEPS[i + 1].label}`;
    mount(stage, renderStep(i));
    announce.textContent = `Step ${i + 1} of ${STEPS.length}: ${STEPS[i].label}. ${stage.querySelector("h2")?.textContent || ""}`;
    const title = stage.querySelector(".scene-copy h2, .report-hero h2");
    if (title) { title.tabIndex = -1; if (opts.focus) title.focus({ preventScroll: true }); }
    watchPanels();
    railButtons[i].scrollIntoView?.({ block: "nearest", inline: "center", behavior: reducedMotion() ? "auto" : "smooth" });
    if (opts.scroll !== false) {
      if (slide) alignToViewport(true);
      else if (el.getBoundingClientRect().top < chromeBottom()) el.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" });
    }
    schedule();
  }

  /* ---- input: no wheel or touch capture; the page scrolls normally. Only the arrow keys move between steps. ---- */
  const scrollable = (n) => {
    if (n.scrollHeight - n.clientHeight <= 2) return false;
    const oy = getComputedStyle(n).overflowY;
    return oy === "auto" || oy === "scroll";
  };
  const step = (dir) => { pause(); go(index + dir, { focus: true }); };
  const busy = () => !!document.querySelector("#drawer.open, dialog[open]");

  function onKey(e) {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.target.closest?.("input, select, textarea, [contenteditable], [role=tablist]:not(.rail), [role=listbox], [role=menu], dialog")) return;
    if (busy()) return;
    const k = e.key;
    if (k !== "ArrowLeft" && k !== "ArrowRight") return;
    if (e.target.closest?.("button, a, summary, [role=button], [role=tab]") && e.target.closest?.("[role=tab]")) return; // rail tabs keep their own arrows
    const forward = k === "ArrowRight";
    if (index === REPORT) {
      // the report is a normal page: only the Left arrow steps back through the walkthrough
      if (!forward) { pause(); go(index - 1, { focus: true }); }
      return;
    }
    if (!forward && index === 0) return;
    e.preventDefault();
    step(forward ? 1 : -1);
  }
  function onVisibility() { if (document.hidden && playing) pause(); }
  document.addEventListener("keydown", onKey);
  document.addEventListener("visibilitychange", onVisibility);

  /* ---- a scene: narrative on the left, evidence on the right ---- */
  function scene(i, title, paragraphs, figs, evidence) {
    const st = STEPS[i];
    const tag = st.sections.length && rep
      ? h("button.section-tag", { type: "button",
        on: { click: () => { pause(); go(REPORT, { section: st.sections[0] }); } } },
      svgIcon(ICON.doc), `In the report: ${st.sections.map((n) => `§${n} ${sectionTitle(sectionByNo(rep, n)?.[0] || "")}`).join(" · ")}`)
      : null;
    const copy = h("div.scene-copy", { tabindex: "0", role: "region", "aria-label": `${st.label}: explanation` },
      h("p.step-no", { text: `Step ${String(i + 1).padStart(2, "0")} · ${st.label}` }),
      h("h2", { text: title }),
      paragraphs.filter(Boolean).map((p) => h("p", null, p)),
      figs ? figures(figs) : null,
      tag);
    const ev = h("div.scene-evidence", { tabindex: "0", role: "region", "aria-label": `${st.label}: evidence` }, evidence);
    const beats = [...copy.children, ...ev.children];
    beats.forEach((b) => b.classList.add("beat"));
    stagger(beats);
    return h("div.scene", null, copy, ev);
  }
  const strong = (t) => h("strong", { text: t });

  /* ---- 1. incident ---- */
  function incident() {
    const total = ref.workloads.length;
    const rules = [
      scenario.required_target_type ? `Restore to ${scenario.required_target_type}` : null,
      scenario.require_immutable ? "Immutable copies only" : null,
      scenario.require_verified_integrity ? "Verified integrity" : null,
      scenario.require_clean_malware_scan ? "Clean malware scan" : null,
      ...(scenario.unavailable_regions || []).map((r) => `${r} region down`),
      ...(scenario.unavailable_targets || []).map((t) => `${t} offline`),
    ].filter(Boolean);
    let hit = 0;
    const map = h("div.estate", { role: "img", "aria-label": `${affected.size} of ${total} workloads affected` }, ref.workloads.map((w) => {
      const on = affected.has(w.workload_id);
      const tile = h("div.wl", { class: on ? "hit" : null, title: `${w.workload_id} · ${w.workload_name}${on ? " · affected" : ""}` },
        h("strong", { text: w.workload_id }), h("span", { text: w.workload_name }));
      if (on) tile.style.setProperty("--i", String(hit++));
      return tile;
    }));
    const win = compromiseWindow(scenario);
    return scene(0, result.scenario_name, [
      scenario.description || null,
      [`It hits `, strong(`${affected.size} of ${total}`), ` workloads in the estate. `, rules.length ? "Recovery has to respect the scenario's rules before anything is restored." : "Standard trust rules apply."],
    ], [
      { label: "Workloads hit", value: affected.size, small: `of ${total}` },
      { label: "Incident", value: fmtDate(scenario.incident_time) },
      scenario.compromise_start_time ? { label: "Compromise window", value: (Date.parse(scenario.incident_time) - Date.parse(scenario.compromise_start_time)) / 60000, fmt: fmtMinutes } : null,
      { label: "Recovery rules", value: rules.length },
    ], [
      h("div.legend-inline", null, h("span", null, h("i.hit"), "Affected by this incident"), h("span", null, h("i"), "Not affected")),
      map,
      win,
      rules.length ? h("div.rules", null, rules.map((r) => h("span.chip.gold", { text: r }))) : null,
    ]);
  }

  /* ---- 2. backup trust ---- */
  function trust() {
    const skipped = plans.reduce((n, p) => n + (p.rejected_points?.length || 0), 0);
    const clean = plans.filter((p) => p.selected_recovery_point_id).length;
    const rows = plans.map((p, i) => {
      const rej = p.rejected_points || [];
      const pts = h("div.pts", null,
        rej.slice(0, 3).map((r) => h("span.pt.skip", { title: `${r.recovery_point_id}: ${r.trust_state} · ${shortRule(r.reason)}` }, icon(TRUST_TONE[r.trust_state] && TRUST_TONE[r.trust_state] !== "good" ? TRUST_TONE[r.trust_state] : "neutral"), r.recovery_point_id)),
        rej.length > 3 ? h("span.chip", { text: `+${rej.length - 3} more skipped` }) : null,
        p.selected_recovery_point_id
          ? h("span.pt.chosen", { title: "Newest point that passes every trust rule" }, icon("good"), `${p.selected_recovery_point_id} · ${fmtDate(p.selected_recovery_point_time)}`)
          : h("span.pt.none", null, icon("critical"), p.blocker ? humanBlocker(p.blocker) : "No usable point"),
        rej.length ? h("span.reason", { text: `Skipped: ${shortRule(rej[0].reason)}` }) : null);
      const row = h("div.trust-row", null, h("div.who", null, h("strong", { text: p.workload_id }), h("span", { text: p.workload_name })), pts);
      row.style.setProperty("--i", String(i));
      row.querySelectorAll(".pt").forEach((x) => x.style.setProperty("--i", String(i)));
      return row;
    });
    const none = plans.length - clean;
    return scene(1, "Which backups can be trusted?", [
      "For each workload the engine walks back from the incident and takes the newest recovery point that passes every trust rule: integrity verified, malware scan clean, immutable where the scenario demands it, and created before any compromise.",
      skipped || none
        ? [strong(`${skipped} newer point${skipped === 1 ? "" : "s"}`), " had to be skipped", none ? [", and ", strong(`${none} workload${none === 1 ? "" : "s"}`), ` ${none === 1 ? "has" : "have"} no usable point at all.`] : "."]
        : "Every workload's newest point is clean.",
    ], [
      { label: "Points skipped", value: skipped },
      { label: "Clean point found", value: clean, small: `of ${plans.length}` },
    ], [
      h("div.legend-inline", null,
        h("span", null, icon("good"), "Chosen: newest trusted point"),
        h("span", null, icon("warning"), "Skipped (struck through); hover for the rule")),
      h("div.trust-rows", null, rows),
    ]);
  }

  /* ---- 3. targets ---- */
  function targets() {
    const tgts = ref.targets;
    const down = new Set([...(scenario.unavailable_targets || []), ...tgts.filter((t) => (scenario.unavailable_regions || []).includes(t.region)).map((t) => t.target_id)]);
    let k = 0;
    const table = h("table.tmatrix", null,
      h("caption.sr-only", { text: "Target eligibility per workload" }),
      h("thead", null, h("tr", null, h("th.wl", { scope: "col", text: "Workload" }),
        tgts.map((t) => h("th", { scope: "col" }, t.target_id, h("small", { text: t.target_name }))))),
      h("tbody", null, plans.map((p) => h("tr", null,
        h("td.wl", null, h("strong", { text: p.workload_id }), h("span", { text: p.workload_name })),
        tgts.map((t) => {
          const chk = (p.target_checks || []).find((c) => c.target_id === t.target_id);
          const chosen = p.selected_target_id === t.target_id;
          const isDown = down.has(t.target_id);
          const ok = chk?.eligible;
          const td = h("td.c", { class: chosen ? "chosen" : ok ? "ok" : isDown ? "down" : null },
            chosen ? [toneIcon("good"), " Chosen"]
              : ok ? [icon("good"), h("span.lbl", { text: "Eligible" })]
                : [icon(isDown ? "critical" : "serious"), h("span.lbl", { text: isDown ? "Offline" : "Rejected" })]);
          td.style.setProperty("--i", String(k++));
          withTooltip(td, `${p.workload_id} on ${t.target_name}`, [
            { label: "Status", value: chosen ? "Chosen" : ok ? "Eligible, not chosen" : isDown ? "Unavailable in this incident" : "Rejected" },
            ...(chk && !chk.eligible && chk.reasons?.length ? [{ label: "Why", value: chk.reasons.join("; ") }] : []),
            ...(chk ? [{ label: "Needs / free", value: `${fmtInt(chk.required_gb)} / ${fmtInt(chk.available_gb)} GB` }] : []),
          ]);
          return td;
        })))));
    const placed = plans.filter((p) => p.selected_target_id);
    const counts = {};
    for (const p of placed) counts[p.selected_target_id] = (counts[p.selected_target_id] || 0) + 1;
    const top = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
    const topT = top ? tgts.find((t) => t.target_id === top[0]) : null;
    return scene(2, "Where can each workload be restored?", [
      "A target qualifies only if it is online in this incident, of the type the scenario requires, isolated when the attack calls for a clean room, and has enough free capacity.",
      topT ? [strong(`${top[1]} of ${plans.length}`), ` workloads land on `, strong(topT.target_name), ` (${topT.target_type}${topT.isolated && !/isolated/i.test(topT.target_type) ? ", isolated" : ""}), so they will compete for its slots and bandwidth.`] : "No workload could be placed on a target.",
    ], [
      { label: "Placed on a target", value: placed.length, small: `of ${plans.length}` },
      { label: "Targets in play", value: Object.keys(counts).length, small: `of ${tgts.length}` },
    ], [
      h("div.legend-inline", null, h("span", null, icon("good"), "Eligible"), h("span", null, icon("serious"), "Rejected or offline (hover for the reason)"), h("span", null, h("i", { style: { background: "var(--ink)", "border-color": "var(--ink)" } }), "Chosen")),
      h("div.table-wrap", { style: { border: "0" } }, table),
    ]);
  }

  /* ---- 4. dependencies and waves ---- */
  function waves() {
    const ws = Object.entries(result.recovery_waves || {}).sort((a, b) => Number(a[0]) - Number(b[0]));
    const byId = Object.fromEntries(plans.map((p) => [p.workload_id, p]));
    const cp = new Set(result.critical_path || []);
    const cols = ws.map(([w, ids], wi) => {
      const col = h("div.wave-col", null, h("h4", { text: `Wave ${w}` }), ids.map((id, i) => {
        const p = byId[id];
        const card = h("button.wl-card", { type: "button", class: cp.has(id) ? "cp" : null, on: { click: () => p && onSelect(p) } },
          h("strong", { text: id }), h("span", { text: p?.workload_name || "" }), p ? verdictBadge(p.verdict) : null);
        card.style.setProperty("--i", String(i));
        return card;
      }));
      col.style.setProperty("--w", String(wi));
      return col;
    });
    const deps = ref.dependencies.filter((d) => affected.has(d.workload_id) && affected.has(d.depends_on_workload_id));
    const cycles = result.circular_dependencies || [];
    return scene(3, "In what order can they come back?", [
      "A workload can only come online after everything it depends on. Wave 1 has no prerequisites; each later wave waits for the one before it.",
      result.critical_path?.length ? ["The longest chain, the ", strong("critical path"), `, is ${result.critical_path.join(" → ")} and sets the earliest time the whole estate is back.`] : null,
    ], [
      { label: "Recovery waves", value: ws.length },
      { label: "Links between them", value: deps.length },
    ], [
      cycles.length ? callout(`${cycles.map((c) => c.join(" → ")).join("; ")}. No safe order exists until one link is broken (try it in the What-if lab).`, "danger", "Circular dependency:") : null,
      h("div.waves", null, cols),
      pathOf(result.critical_path, result.critical_path_minutes),
    ]);
  }

  /* ---- 5. schedule ---- */
  function schedule5() {
    const used = (result.target_utilization || []).filter((t) => t.assigned_workloads?.length);
    const busiest = [...used].sort((a, b) => (b.busy_minutes || 0) - (a.busy_minutes || 0))[0];
    const last = Math.max(0, ...plans.map((p) => p.online_minutes || 0));
    return scene(4, "How long does the queue get?", [
      "Restores compete for target slots and bandwidth. Each bar is one workload from the incident until it is back online: queueing for a slot, retrieving the copy, transferring, restoring, waiting for prerequisites and validating.",
      busiest ? [strong(busiest.target_name), ` is busy for ${fmtMinutes(busiest.busy_minutes)} with ${busiest.assigned_workloads.length} restore(s) through ${busiest.concurrent_recoveries} slot(s) at ${fmtInt(busiest.bandwidth_mbps)} Mbps.`] : null,
    ], [
      { label: "Last workload online", value: last, fmt: fmtMinutes },
      { label: "Targets used", value: used.length },
    ], [
      timelineChart(plans, { onSelect }),
      used.length ? h("div", null, h("p.section-title", { style: { margin: "4px 0 12px" }, text: "Target load" }), utilisationList(used)) : null,
    ]);
  }

  /* ---- 6 and 7. objectives ---- */
  const byOverrun = (metric) => [...plans].sort((a, b) => {
    const va = metricValues(a, metric), vb = metricValues(b, metric);
    const ra = va.estimate == null ? Infinity : va.estimate / va.objective;
    const rb = vb.estimate == null ? Infinity : vb.estimate / vb.objective;
    return rb - ra;
  });
  const worstOf = (metric) => plans.map((p) => ({ p, v: metricValues(p, metric) })).filter((x) => x.v.estimate != null && x.v.objective)
    .sort((a, b) => b.v.estimate / b.v.objective - a.v.estimate / a.v.objective)[0];

  function rpo() {
    const met = plans.filter((p) => p.rpo_verdict === "Met").length;
    const w = worstOf("rpo");
    return scene(5, "How much data is lost?", [
      "RPO is how much data the business can afford to lose. Data loss is the gap between the incident and the recovery point the engine could trust, so skipped points push it up.",
      w ? [strong(`${plans.length - met} of ${plans.length}`), " workloads lose more than their objective. The worst, ", strong(w.p.workload_id), `, loses ${fmtMinutes(w.v.estimate)} against ${fmtMinutes(w.v.objective)}.`] : null,
    ], [
      { label: "Within RPO", value: met, small: `of ${plans.length}` },
      { label: "Worst data loss", value: w ? w.v.estimate : null, fmt: fmtMinutes },
    ], [objectiveChart(byOverrun("rpo"), "rpo", { onSelect, estimateLabel: "Modelled data loss" })]);
  }

  function rto() {
    const met = plans.filter((p) => p.rto_verdict === "Met").length;
    const w = worstOf("rto");
    return scene(6, "How long until it is back?", [
      "RTO is how long the business can be without the workload. The model adds up the six stages; P50 and P90 come from a seeded Monte Carlo, so the same seed always gives the same answer.",
      w ? [strong(`${plans.length - met} of ${plans.length}`), " workloads miss their RTO. The worst, ", strong(w.p.workload_id), ` takes ${fmtMinutes(w.v.estimate)} against ${fmtMinutes(w.v.objective)}`, w.p.bottleneck ? `. Slowest stage: ${w.p.bottleneck}.` : "."] : null,
    ], [
      { label: "Within RTO", value: met, small: `of ${plans.length}` },
      { label: "Largest overrun", value: w && w.v.estimate > w.v.objective ? w.v.estimate / w.v.objective : null, fmt: (n) => `${n >= 10 ? fmtInt(n) : fmt1(n)}×` },
    ], [
      objectiveChart(byOverrun("rto"), "rto", { onSelect }),
      w ? h("div", null, h("p.section-title", { style: { margin: "4px 0 12px" }, text: `Where ${w.p.workload_id}'s time goes` }), componentBar(w.p.rto_breakdown)) : null,
    ]);
  }

  /* ---- 8. bottleneck and fixes ---- */
  function fixes() {
    const recs = reportActions(rep, result);
    const used = (result.target_utilization || []).filter((t) => t.assigned_workloads?.length);
    const list = h("ol.recs", null, recs.map((r, i) => {
      const m = /^(WL\d+):\s*(.*)$/.exec(r);
      const li = h("li", null, h("span", null, m ? [h("strong", { text: m[1] }), m[2]] : r));
      li.style.setProperty("--i", String(i));
      return li;
    }));
    return scene(7, "What is holding recovery back?", [
      "The engine names the shared constraint that delays recovery most, then works out which change would close each workload's gap.",
      result.bottleneck_summary || "No shared bottleneck.",
    ], [
      { label: "Corrective actions", value: recs.length },
      { label: "Targets used", value: used.length },
    ], [
      callout(result.bottleneck_summary || "No shared bottleneck.", "info", "Bottleneck:"),
      recs.length ? list : h("p.muted", { text: "No corrective action needed." }),
      navigate ? h("div.row", null, h("button.btn.sm", { type: "button", on: { click: () => navigate("what-if", { scenario: result.scenario_id, baseline: result.simulation_id }) } }, "Test a fix in the What-if lab")) : null,
    ]);
  }

  /* ---- 9. verdict ---- */
  function verdict() {
    const tone = VERDICT_TONE[result.overall_verdict] || "neutral";
    const missed = plans.filter((p) => p.verdict !== "Met").length;
    const blocked = plans.filter((p) => p.verdict === "Blocked").length;
    const wRto = worstOf("rto");
    const headline = missed
      ? `${missed} of ${plans.length} workloads miss an objective in this ${result.scenario_name.toLowerCase()}.`
      : `All ${plans.length} workloads meet RPO and RTO in this ${result.scenario_name.toLowerCase()}.`;
    const worst = [...plans].sort((a, b) => VERDICT_RANK[b.verdict] - VERDICT_RANK[a.verdict])[0];
    return scene(8, "The verdict", [
      "The overall verdict is the worst verdict of any affected workload: Blocked, then Failed, then At risk, then Met.",
      worst && worst.verdict !== "Met" ? ["It is set by ", strong(`${worst.workload_id} · ${worst.workload_name}`), `: ${worst.blocker ? humanBlocker(worst.blocker).toLowerCase() : `${worst.verdict.toLowerCase()} on ${worst.rpo_verdict !== "Met" ? "RPO" : "RTO"}`}.`] : null,
    ], null, [
      h("div.stamp", { dataset: { tone }, role: "status", "aria-label": `Overall verdict ${result.overall_verdict}` }, toneIcon(tone), result.overall_verdict),
      h("p.headline", { text: headline }),
      figures([
        { label: "Meet both objectives", value: plans.length - missed, small: `of ${plans.length}` },
        { label: "Blocked outright", value: blocked },
        { label: "Restore time along critical path", value: result.critical_path_minutes, fmt: fmtMinutes },
        { label: "Largest RTO overrun", value: wRto && wRto.v.estimate > wRto.v.objective ? wRto.v.estimate / wRto.v.objective : null, fmt: (n) => `${n >= 10 ? fmtInt(n) : fmt1(n)}×` },
      ]),
      verdictDistribution(plans),
    ]);
  }

  /* ---- 10. final report ---- */
  function report() {
    const tone = VERDICT_TONE[result.overall_verdict] || "neutral";
    const missed = plans.filter((p) => p.verdict !== "Met").length;
    const hero = h("div.report-hero", null,
      h("div", null,
        h("p.kicker", { text: "Recovery readiness report" }),
        h("h2", { text: result.scenario_name }),
        h("p", { text: `${missed ? `${missed} of ${plans.length} workloads miss an objective.` : `All ${plans.length} workloads meet RPO and RTO.`} ${result.bottleneck_summary || ""}` }),
        h("div.meta", null,
          h("span", { text: result.simulation_id }),
          h("span", { text: `inputs ${String(result.inputs_hash || "").slice(0, 16)}` }),
          h("span", { text: "simulation only · synthetic data" }))),
      h("div", null, badge(result.overall_verdict, tone, { lg: true })));
    const body = h("div.report-body", null,
      rep ? h("div.stack", { style: { gap: "10px" } }, h("p.section-title", { style: { margin: "0" }, text: "Download or share" }), downloadOptions(rep))
        : callout("The report could not be loaded, so downloads are unavailable. The results below come straight from the simulation.", "danger", "Report unavailable."),
      rep ? reportTabs(rep, {
        startSection: reportSection || 1,
        extra: [["results", "Interactive results", null, () => renderResults(result, { ref, navigate })]],
      }) : renderResults(result, { ref, navigate }),
      h("div.row", null,
        onReplay ? h("button.btn", { type: "button", on: { click: () => { reportSection = null; go(0); play(); } } }, svgIcon(ICON.play, "fill"), "Replay walkthrough") : null,
        navigate ? h("button.btn", { type: "button", on: { click: () => navigate("restore", { scenario: result.scenario_id }) } }, "Prove it with a controlled restore") : null,
        navigate ? h("button.btn", { type: "button", on: { click: () => navigate("reports", { sim: result.simulation_id }) } }, "Open in Reports") : null));
    return h("div.scene.wide", null, h("div", null, hero, body));
  }

  const RENDER = [incident, trust, targets, waves, schedule5, rpo, rto, fixes, verdict, report];
  function renderStep(i) {
    try { return RENDER[i](); }
    catch (err) { console.error(err); return callout(String(err?.message || err), "danger", "This step could not be drawn."); }
  }

  setPlayButton();
  fitStage();
  go(index);
  return {
    el,
    align() { if (index < REPORT) alignToViewport(false); else fitStage(); },
    cleanup() {
      clearTimeout(timer);
      stopEta();
      ro?.disconnect();
      fadeRo?.disconnect();
      root.classList.remove("sim-slides");
      window.removeEventListener("resize", onResize);
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("visibilitychange", onVisibility);
      document.querySelector(".print-report")?.remove();
      document.body.classList.remove("has-print-report");
    },
  };
}

/** Compromise window drawn against the hours before the incident. */
function compromiseWindow(sc) {
  const inc = Date.parse(sc.incident_time);
  const comp = Date.parse(sc.compromise_start_time);
  if (!Number.isFinite(inc) || !Number.isFinite(comp) || comp >= inc) return null;
  const span = Math.max((inc - comp) * 2.4, 24 * 3600e3);
  const pct = (t) => ((t - (inc - span)) / span) * 100;
  const mins = (inc - comp) / 60000;
  return h("div", null,
    h("div.window", { role: "img", "aria-label": `Compromise window of ${fmtMinutes(mins)} before the incident` },
      h("div.axis"),
      h("div.zone", { style: { left: `${pct(comp)}%`, width: `${100 - pct(comp)}%` } }),
      h("div.pin.up", { style: { left: `${pct(comp)}%` } }, h("span", { text: `Compromise from ${fmtDate(sc.compromise_start_time)}` })),
      h("div.pin.end", { style: { left: "calc(100% - 2px)" } }, h("span", { text: `Incident ${fmtDate(sc.incident_time)}` }))),
    h("p.small.muted", { text: `Backups taken in the hatched ${fmtMinutes(mins)} before the incident may carry the attacker, so the engine will not trust them.` }));
}
