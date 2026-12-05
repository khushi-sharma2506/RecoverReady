// Thin, defensive client for the RecoverReady API. Same-origin only; identity travels in headers.
import { state, forbiddenMessage } from "./state.js";

const BASE = "/api/v1";
const DEFAULT_TIMEOUT_MS = 20000;

export class ApiError extends Error {
  constructor(message, status, detail) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

/** FastAPI errors come as {detail: string} or {detail: [{loc, msg}]}; turn both into one readable line. */
function describeError(status, body) {
  const detail = body && body.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => `${(d.loc || []).filter((x) => x !== "body").join(".") || "request"}: ${d.msg}`).join("; ");
  }
  if (status === 403) return "Your role is not allowed to do this.";
  if (status === 404) return "Not found.";
  return `Request failed (HTTP ${status}).`;
}

async function request(method, path, { body, signal, timeout = DEFAULT_TIMEOUT_MS, headers = {}, raw = false } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(new DOMException("timeout", "TimeoutError")), timeout);
  if (signal) {
    if (signal.aborted) ctrl.abort(signal.reason);
    else signal.addEventListener("abort", () => ctrl.abort(signal.reason), { once: true });
  }
  const init = {
    method,
    signal: ctrl.signal,
    credentials: "same-origin",
    cache: "no-store",
    headers: {
      Accept: "application/json",
      "X-Actor": state.identity.actor,
      "X-Role": state.identity.role,
      ...headers,
    },
  };
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path.startsWith("/") ? path : `${BASE}/${path}`, init);
  } catch (err) {
    if (err?.name === "AbortError" && signal?.aborted) throw err; // superseded by a newer request
    if (ctrl.signal.aborted) throw new ApiError("The server took too long to answer. Try again.", 0);
    throw new ApiError("Cannot reach the RecoverReady API. Check that the service is running.", 0);
  } finally {
    clearTimeout(timer);
  }
  if (raw) return res;
  let data = null;
  const text = await res.text();
  if (text) {
    try { data = JSON.parse(text); } catch { data = { detail: text.slice(0, 300) }; }
  }
  if (!res.ok) {
    if (res.status === 403) {
      // Persona-aware wording; main.js listens and shows it as a toast. Other errors pass through untouched.
      const message = forbiddenMessage(typeof data?.detail === "string" ? data.detail : "");
      window.dispatchEvent(new CustomEvent("rr:forbidden", { detail: { message } }));
      throw new ApiError(message, 403, data?.detail);
    }
    throw new ApiError(describeError(res.status, data), res.status, data?.detail);
  }
  return data;
}

const enc = encodeURIComponent;

export const api = {
  health: (o) => request("GET", "/health", o),
  roles: (o) => request("GET", "roles", o),
  workloads: (o) => request("GET", "workloads", o),
  scenarios: (o) => request("GET", "scenarios?include_extended=true", o),  // the server only adds packs that fit the loaded data
  targets: (o) => request("GET", "targets", o),
  dependencies: (o) => request("GET", "dependencies", o),
  recoveryPoints: (wl, scenarioId, o) =>
    request("GET", `recovery-points/${enc(wl)}${scenarioId ? `?scenario_id=${enc(scenarioId)}` : ""}`, o),
  backupHistory: (wl, o) => request("GET", `backup-history/${enc(wl)}`, o),
  simulate: (body, o) => request("POST", "simulate", { ...o, body }),
  whatIf: (body, o) => request("POST", "what-if", { ...o, body }),
  simulations: (o) => request("GET", "simulations", o),
  simulation: (id, o) => request("GET", `simulations/${enc(id)}`, o),
  report: (id, o) => request("GET", `reports/${enc(id)}`, o),
  reportUrl: (id, fmt) => `${BASE}/reports/${enc(id)}/${enc(fmt)}`,
  restore: (body, idemKey, o) => request("POST", "restore", { ...o, body, headers: idemKey ? { "Idempotency-Key": idemKey } : {} }),
  approveRestore: (id, body, o) => request("POST", `restore/${enc(id)}/approve`, { ...o, body }),
  restores: (o) => request("GET", "restores", o),
  restoreValidation: (id, o) => request("GET", `restore/${enc(id)}/validation`, o),
  audit: (o) => request("GET", "audit", o),
  auditVerify: (o) => request("GET", "audit/verify", o),
};

/** Unwrap list endpoints that may return a bare array or {items: []}. */
export const items = (data) => (Array.isArray(data) ? data : data?.items ?? []);
