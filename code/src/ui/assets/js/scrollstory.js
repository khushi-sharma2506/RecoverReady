// Scroll scenes: a pinned full-viewport stage whose content changes scene by scene as the page scrolls.
// Native scrolling only (no wheel hijack). Motion is opacity/translateY via CSS classes.
// Pages call scrollScenes() and return the .destroy of the result from render(), so route cleanup removes everything.
import { h } from "./dom.js";

const reduced = () => Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
const noop = () => {};

/** Legacy name kept so pages not yet migrated still load; it does nothing (content stays stacked and visible). */
export function scrollStory() { return noop; }

function stubApi() {
  return { goTo: noop, index: () => 0, pauseAutoplay: noop, resumeAutoplay: noop, isAutoplaying: () => false, onChange: () => noop, destroy: noop };
}

/**
 * scrollScenes(rootEl, { scenes: [{el, label}], pin: el|null, cue: true, rail: true,
 *                        autoplay: null | { dwell: (i) => ms, onScene?: (i) => void } })
 *   -> { goTo(i), index(), pauseAutoplay(), resumeAutoplay(), isAutoplaying(), onChange(fn), destroy() }
 * On any failure the DOM is restored (scenes stacked as before) and an inert API is returned.
 */
export function scrollScenes(rootEl, opts = {}) {
  const undo = [];
  const restore = () => { for (const f of undo.splice(0).reverse()) { try { f(); } catch { /* ignore */ } } };
  try { return build(rootEl, opts, undo, restore); }
  catch (err) { console.error("scrollScenes failed; showing stacked layout", err); restore(); return stubApi(); }
}

function build(rootEl, opts, undo, restore) {
  const { pin = null, cue = true, rail = true, autoplay = null } = opts;
  const items = (opts.scenes || []).filter((x) => x && x.el);
  if (!rootEl || items.length === 0) return stubApi();
  const N = items.length;
  const docEl = document.documentElement;

  // ---- structure: track > stage > (pin, scenes[, rail, cue]) ; scenes are moved in and restored on destroy
  const anchor = document.createComment("scroll-scenes");
  const first = items[0].el;
  first.parentNode.insertBefore(anchor, first);
  const track = h("div.ss-track", { style: { "--ss-n": String(N) } });
  const stage = h("div.ss-stage");
  const scenesBox = h("div.ss-scenes");
  const originals = items.map((it) => ({ el: it.el, parent: it.el.parentNode, next: it.el.nextSibling }));
  const pinOrig = pin ? { parent: pin.parentNode, next: pin.nextSibling } : null;
  anchor.parentNode.insertBefore(track, anchor);
  track.append(stage);
  if (pin) { pin.classList.add("ss-pinned"); stage.append(pin); }
  stage.append(scenesBox);
  items.forEach((it, i) => {
    it.el.classList.add("ss-scene");
    it.el.dataset.ssIndex = String(i);
    scenesBox.append(it.el);
  });
  rootEl.classList.add("ss-root");
  undo.push(() => {
    rootEl.classList.remove("ss-root");
    originals.forEach((o, i) => {
      const el = o.el;
      el.classList.remove("ss-scene", "is-active", "is-before", "is-after", "ss-more");
      el.removeAttribute("aria-hidden"); el.removeAttribute("inert"); delete el.dataset.ssIndex;
      if (anchor.parentNode) anchor.parentNode.insertBefore(el, anchor); // keeps original order
      void i;
    });
    if (pin) { pin.classList.remove("ss-pinned"); if (anchor.parentNode) anchor.parentNode.insertBefore(pin, items[0].el); }
    void pinOrig;
    track.remove(); anchor.remove();
  });

  // ---- state
  let active = -1;
  let destroyed = false;
  const listeners = new Set();
  const behavior = () => (reduced() ? "auto" : "smooth");
  // Sticky header offset: --appbar-h, but on narrow screens (.appbar is display:contents) only the sticky tab row counts.
  const appbar = () => {
    const v = parseFloat(getComputedStyle(docEl).getPropertyValue("--appbar-h")) || 0;
    const tb = document.querySelector(".tabbar");
    if (tb && getComputedStyle(tb).position === "sticky") {
      const r = tb.getBoundingClientRect();
      return Math.max(v, Math.ceil((parseFloat(getComputedStyle(tb).top) || 0) + r.height));
    }
    return v;
  };
  const syncTop = () => track.style.setProperty("--ss-top", `${appbar()}px`);
  const trackTopAbs = () => track.getBoundingClientRect().top + window.scrollY;
  const offsetFor = (i) => Math.round(trackTopAbs() - appbar() + i * stage.offsetHeight);

  // ---- rail and cue (inside the stage, never over content: .ss-scenes reserves their space)
  let railEl = null, ticks = [], cueEl = null;
  const goTo = (i, instant = false) => {
    if (destroyed) return;
    const k = Math.max(0, Math.min(N - 1, i));
    noteProgrammatic(offsetFor(k));
    window.scrollTo({ top: offsetFor(k), behavior: instant || reduced() ? "auto" : "smooth" });
  };
  if (rail && N > 1) {
    ticks = items.map((it, i) => h("button.ss-tick", {
      type: "button", "aria-label": `${it.label || `Scene ${i + 1}`} (${i + 1} of ${N})`,
      on: { click: () => { userAction(); goTo(i); } },
    }, h("span.ss-tick-label", { "aria-hidden": "true" }, it.label || `Scene ${i + 1}`)));
    railEl = h("nav.ss-rail", { "aria-label": "Scenes" }, ...ticks, h("span.ss-rail-fill", { "aria-hidden": "true" }));
    railEl.addEventListener("keydown", (e) => {
      const at = Math.max(0, ticks.indexOf(document.activeElement));
      const go = (i) => { e.preventDefault(); userAction(); goTo(i); ticks[Math.max(0, Math.min(N - 1, i))].focus({ preventScroll: true }); };
      if (e.key === "Home") go(0);
      else if (e.key === "End") go(N - 1);
      else if (e.key === "ArrowDown" || e.key === "ArrowRight") go(at + 1);
      else if (e.key === "ArrowUp" || e.key === "ArrowLeft") go(at - 1);
    });
    stage.append(railEl);
    stage.classList.add("ss-has-rail");
  }
  if (cue) {
    cueEl = h("div.ss-cue", { "aria-hidden": "true" }, h("span.ss-cue-word", null, "scroll"), h("span.ss-cue-line"));
    stage.append(cueEl);
    stage.classList.add("ss-has-cue");
  }

  // ---- paint: active scene from scroll progress through the track
  let cueGone = false;
  const compute = () => {
    const H = stage.offsetHeight || 1;
    const s = appbar() - track.getBoundingClientRect().top;
    return { s, i: Math.max(0, Math.min(N - 1, Math.round(s / H))) };
  };
  const paintMore = () => {
    const el = items[Math.max(0, active)]?.el;
    if (!el) return;
    const more = el.scrollHeight > el.clientHeight + 2 && el.scrollTop + el.clientHeight < el.scrollHeight - 2;
    el.classList.toggle("ss-more", more);
  };
  const apply = (i) => {
    items.forEach((it, k) => {
      const el = it.el;
      el.classList.toggle("is-active", k === i);
      el.classList.toggle("is-before", k < i);
      el.classList.toggle("is-after", k > i);
      if (k === i) { el.removeAttribute("aria-hidden"); el.removeAttribute("inert"); }
      else { el.setAttribute("aria-hidden", "true"); el.setAttribute("inert", ""); }
    });
    ticks.forEach((t, k) => { t.classList.toggle("is-active", k === i); t.classList.toggle("is-done", k < i); if (k === i) t.setAttribute("aria-current", "step"); else t.removeAttribute("aria-current"); });
    if (railEl) railEl.style.setProperty("--ss-progress", N > 1 ? String(i / (N - 1)) : "1");
    stage.dataset.scene = String(i);
  };
  const paint = () => {
    if (destroyed) return;
    const { s, i } = compute();
    if (s > 6 && !cueGone) { cueGone = true; cueEl?.classList.add("is-gone"); }
    if (i !== active) {
      active = i; apply(i); paintMore();
      for (const fn of [...listeners]) { try { fn(i); } catch (e) { console.error(e); } }
      if (autoplay?.onScene) { try { autoplay.onScene(i); } catch (e) { console.error(e); } }
      if (playing) schedule();
    }
  };
  let raf = 0;
  const request = () => { if (!raf) raf = requestAnimationFrame(() => { raf = 0; paint(); }); };
  const onScroll = () => { request(); checkUserScroll(); };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", request);
  window.addEventListener("resize", syncTop);
  syncTop();
  const innerScroll = () => paintMore();
  items.forEach((it) => it.el.addEventListener("scroll", innerScroll, { passive: true }));
  let ro = null;
  if (typeof ResizeObserver === "function") { ro = new ResizeObserver(() => { syncTop(); request(); paintMore(); }); ro.observe(stage); const tbEl = document.querySelector(".tabbar, .appbar"); if (tbEl) ro.observe(tbEl); items.forEach((it) => ro.observe(it.el)); }
  undo.push(() => {
    window.removeEventListener("scroll", onScroll); window.removeEventListener("resize", request); window.removeEventListener("resize", syncTop);
    items.forEach((it) => it.el.removeEventListener("scroll", innerScroll));
    if (ro) ro.disconnect();
    if (raf) cancelAnimationFrame(raf); raf = 0;
  });

  // ---- autoplay: own programmatic scrolling; any user input pauses it
  let playing = false, timer = 0, progTarget = null, progTimer = 0, lastY = window.scrollY;
  function noteProgrammatic(target) {
    progTarget = target; clearTimeout(progTimer);
    progTimer = setTimeout(() => { progTarget = null; lastY = window.scrollY; }, 1400);
  }
  const clearTimer = () => { clearTimeout(timer); timer = 0; };
  function schedule() {
    clearTimer();
    if (!playing || destroyed || active >= N - 1) { if (playing && active >= N - 1) { playing = false; } return; }
    const ms = Math.max(400, Number(autoplay.dwell ? autoplay.dwell(active) : 4000) || 4000);
    timer = setTimeout(() => {
      timer = 0;
      if (!playing || destroyed) return;
      const { s } = compute();
      if (s < -appbar() * 0 - 4 || s > (N - 1) * stage.offsetHeight + 4) { pauseAutoplay(); return; } // scrolled away
      goTo(active + 1);
    }, ms);
  }
  function pauseAutoplay() { playing = false; clearTimer(); notifyPlay(); }
  function resumeAutoplay() {
    if (!autoplay || reduced() || destroyed) return;
    if (active >= N - 1) { notifyPlay(); return; }
    playing = true; lastY = window.scrollY; schedule(); notifyPlay();
  }
  function userAction() { if (playing) pauseAutoplay(); }
  function checkUserScroll() {
    if (!playing) { lastY = window.scrollY; return; }
    const y = window.scrollY;
    if (progTarget !== null) { if (Math.abs(y - progTarget) <= 2) { progTarget = null; clearTimeout(progTimer); lastY = y; } return; }
    if (Math.abs(y - lastY) > 2) pauseAutoplay();
    lastY = y;
  }
  const playListeners = new Set();
  function notifyPlay() { for (const fn of [...playListeners]) { try { fn(playing); } catch { /* ignore */ } } }
  if (autoplay) {
    for (const evt of ["wheel", "touchstart", "keydown", "mousedown", "pointerdown"]) {
      window.addEventListener(evt, userAction, { passive: true, capture: true });
      undo.push(() => window.removeEventListener(evt, userAction, { capture: true }));
    }
  }
  undo.push(() => { clearTimer(); clearTimeout(progTimer); playing = false; playListeners.clear(); listeners.clear(); });

  // initial paint, then optional autoplay start
  paint();
  if (autoplay && !reduced()) resumeAutoplay();

  let done = false;
  const destroy = () => { if (done) return; done = true; destroyed = true; restore(); };
  return {
    goTo: (i) => goTo(i),
    index: () => Math.max(0, active),
    pauseAutoplay, resumeAutoplay,
    isAutoplaying: () => playing,
    onChange: (fn) => { listeners.add(fn); return () => listeners.delete(fn); },
    onPlayState: (fn) => { playListeners.add(fn); return () => playListeners.delete(fn); },
    destroy,
  };
}
