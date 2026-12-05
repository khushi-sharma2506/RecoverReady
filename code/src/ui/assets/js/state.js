// Small shared store: identity, cached reference data, and the most recent simulation.
// Only the display name and role are kept in localStorage; nothing sensitive is persisted.

const STORE_KEY = "recoverready.identity";
const VALID_ROLES = ["Viewer", "AppOwner", "BackupEngineer", "RecoveryApprover"];

function loadIdentity() {
  try {
    const raw = JSON.parse(localStorage.getItem(STORE_KEY) || "{}");
    const actor = typeof raw.actor === "string" ? raw.actor.replace(/[^\w.@ -]/g, "").slice(0, 40) : "";
    const role = VALID_ROLES.includes(raw.role) ? raw.role : "BackupEngineer";
    return { actor: actor || "analyst.one", role };
  } catch {
    return { actor: "analyst.one", role: "BackupEngineer" };
  }
}

const listeners = new Set();

export const state = {
  identity: loadIdentity(),
  roles: null,        // {role: Set(permissions)} from /api/v1/roles
  ref: null,          // {scenarios, workloads, targets, dependencies}
  lastResult: null,   // most recent SimulationResult this session
  selectedScenario: null,
};

export function setIdentity(patch) {
  const next = { ...state.identity, ...patch };
  next.actor = String(next.actor || "").replace(/[^\w.@ -]/g, "").slice(0, 40) || "analyst.one";
  if (!VALID_ROLES.includes(next.role)) next.role = "Viewer";
  state.identity = next;
  try { localStorage.setItem(STORE_KEY, JSON.stringify(next)); } catch { /* storage may be disabled */ }
  emit("identity");
}

export function setResult(result) {
  state.lastResult = result;
  emit("result");
}

/** Permission check for UI affordances only; the API enforces the same matrix on every call. */
export function can(permission) {
  const perms = state.roles?.[state.identity.role];
  return perms ? perms.has(permission) : false;
}

export function onChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function emit(kind) {
  for (const fn of listeners) {
    try { fn(kind); } catch (e) { console.error(e); }
  }
}

export const ROLE_LABEL = {
  Viewer: "Viewer",
  AppOwner: "Application owner",
  BackupEngineer: "Backup engineer",
  RecoveryApprover: "Recovery approver",
};
