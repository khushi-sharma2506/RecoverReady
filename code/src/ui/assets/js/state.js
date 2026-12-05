// Small shared store: persona/identity, cached reference data, and the most recent simulation.
//
// PERSONA CONTRACT (the UI exposes two personas; the backend keeps its four roles untouched):
//   state.persona                'operator' | 'approver'
//   state.identity.role          BACKEND role string sent as X-Role (Operator -> BackupEngineer, Approver -> RecoveryApprover)
//   state.identity.actor         FIXED actor sent as X-Actor (operator.one / approver.one); never user-editable
//   PERSONAS[key]                { key, label, blurb, backendRole, actor, can:{simulate,whatif,requestRestore,executeRestore,approve}, banner }
//   currentPersona()             PERSONAS entry for the active persona
//   isApprover() / isOperator()  booleans
//   can(action)                  persona action: simulate|whatif|requestRestore|executeRestore|approve.
//                                Also accepts legacy backend permission names (run_simulation, run_what_if, request_restore,
//                                execute_restore, approve_restore, ...): persona gate AND the server's /roles matrix.
//   personaReason(action)        one-line reason text for a disabled action ("" when allowed)
//   setPersona(key)              switch persona (persists, emits "identity" + "persona" to onChange listeners)
//   onChange(fn)                 fn(kind) with kind "identity" | "persona" | "result"; pages re-render on "persona" via main.js route()
// The URL query ?as=approver|operator is read at startup (before the hash) and overrides the persisted choice.
// The server's 403 stays the real enforcement; api.js turns a 403 into "Not permitted for <persona>: <reason>".

const STORE_KEY = "recoverready.persona";

export const PERSONAS = {
  operator: {
    key: "operator",
    label: "Operator",
    blurb: "Runs simulations and what-ifs, requests and executes restores.",
    backendRole: "BackupEngineer",
    actor: "operator.one",
    can: { simulate: true, whatif: true, requestRestore: true, executeRestore: true, approve: false },
    banner: "You are acting as Operator: you can run simulations and what-ifs, request a restore and execute an approved one. You cannot approve restores.",
  },
  approver: {
    key: "approver",
    label: "Approver",
    blurb: "Approves or rejects restore requests raised by someone else.",
    backendRole: "RecoveryApprover",
    actor: "approver.one",
    can: { simulate: false, whatif: false, requestRestore: false, executeRestore: false, approve: true },
    banner: "You are acting as Approver: you can approve or reject restores. You cannot run simulations or request restores.",
  },
};

const REASONS = {
  operator: {
    approve: "Operators cannot approve restores (four-eyes: a different person must approve). Switch to Approver.",
  },
  approver: {
    simulate: "Approvers do not run simulations. Switch to Operator.",
    whatif: "Approvers do not run what-ifs. Switch to Operator.",
    requestRestore: "Approvers do not request restores. Switch to Operator.",
    executeRestore: "Approvers do not execute restores. Switch to Operator.",
  },
};

const LEGACY = {
  run_simulation: "simulate", run_what_if: "whatif", request_restore: "requestRestore",
  execute_restore: "executeRestore", approve_restore: "approve",
};

function readStored() {
  try { const v = localStorage.getItem(STORE_KEY); return PERSONAS[v] ? v : null; } catch { return null; }
}
function readUrl() {
  try { const v = (new URLSearchParams(location.search).get("as") || "").toLowerCase(); return PERSONAS[v] ? v : null; } catch { return null; }
}
function identityFor(key) {
  return { actor: PERSONAS[key].actor, role: PERSONAS[key].backendRole };
}

const initial = readUrl() || readStored() || "operator";
const listeners = new Set();

export const state = {
  persona: initial,
  identity: identityFor(initial),
  roles: null,        // {role: Set(permissions)} from /api/v1/roles
  ref: null,          // {scenarios, workloads, targets, dependencies}
  lastResult: null,   // most recent SimulationResult this session
  selectedScenario: null,
};
if (readUrl()) { try { localStorage.setItem(STORE_KEY, initial); } catch { /* storage may be disabled */ } }

export const currentPersona = () => PERSONAS[state.persona];
export const isApprover = () => state.persona === "approver";
export const isOperator = () => state.persona === "operator";

export function setPersona(key) {
  if (!PERSONAS[key] || key === state.persona) return;
  state.persona = key;
  state.identity = identityFor(key);
  try { localStorage.setItem(STORE_KEY, key); } catch { /* storage may be disabled */ }
  emit("identity");
  emit("persona");
}

export function setResult(result) {
  state.lastResult = result;
  emit("result");
}

/** Persona action check (UI affordance only; the API enforces the real matrix on every call). */
export function can(action) {
  const key = LEGACY[action] || action;
  if (key in PERSONAS.operator.can) {
    if (!currentPersona().can[key]) return false;
    const perms = state.roles?.[state.identity.role];
    return perms && LEGACY_REV[key] ? perms.has(LEGACY_REV[key]) : true;
  }
  const perms = state.roles?.[state.identity.role];
  return perms ? perms.has(action) : false;
}
const LEGACY_REV = Object.fromEntries(Object.entries(LEGACY).map(([k, v]) => [v, k]));

/** One-line reason an action is unavailable for the current persona ("" when allowed). */
export function personaReason(action) {
  const key = LEGACY[action] || action;
  if (can(key)) return "";
  return REASONS[state.persona]?.[key] || `Not permitted for ${currentPersona().label}.`;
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

/** Friendly 403 text for the active persona; `detail` is the server's own wording. */
export function forbiddenMessage(detail) {
  const p = currentPersona();
  const d = typeof detail === "string" && detail ? detail.replace(/\.$/, "") : "";
  return `Not permitted for ${p.label}: ${d || p.banner.split(": ")[1].replace(/\.$/, "")}.`;
}

export const ROLE_LABEL = {
  Viewer: "Viewer",
  AppOwner: "Application owner",
  BackupEngineer: "Operator",
  RecoveryApprover: "Approver",
};
