import React, { useEffect, useState } from "react";
import { CheckCircle2, ShieldCheck, XCircle } from "lucide-react";
import { api } from "../api";
import type {
  RecoveryPoint,
  RecoveryTarget,
  RestoreEvidence,
  Role,
  Scenario,
  Workload,
} from "../types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  workloads: Workload[];
  targets: RecoveryTarget[];
  scenarios: Scenario[];
  role: Role;
  onChanged: () => void;
}

export const RestoreTab: React.FC<Props> = ({
  workloads,
  targets,
  scenarios,
  role,
  onChanged,
}) => {
  const [workloadId, setWorkloadId] = useState("WL001");
  const [scenarioId, setScenarioId] = useState("SCN002");
  const [rps, setRps] = useState<RecoveryPoint[]>([]);
  const [rpId, setRpId] = useState("");
  const [targetId, setTargetId] = useState("TGT003");
  const [requestedBy, setRequestedBy] = useState("alice.engineer");
  const [approverName, setApproverName] = useState("carol.approver");
  const [twoStep, setTwoStep] = useState(true);
  const [restores, setRestores] = useState<RestoreEvidence[]>([]);
  const [selectedEvidence, setSelectedEvidence] = useState<RestoreEvidence | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadRestores = async () => {
    const res = await api.restores();
    setRestores(res.items);
    if (res.items.length && !selectedEvidence) {
      setSelectedEvidence(res.items[0]);
    }
  };

  useEffect(() => {
    loadRestores().catch(() => {});
  }, []);

  useEffect(() => {
    api
      .recoveryPoints(workloadId, scenarioId)
      .then((res) => {
        setRps(res.items);
        const firstTrusted = res.items.find((r) => r.trust_state === "Trusted") ?? res.items[0];
        setRpId(firstTrusted?.recovery_point_id ?? "");
      })
      .catch(() => {});
  }, [workloadId, scenarioId]);

  const submitRestore = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);
    try {
      const payload: Record<string, unknown> = {
        workload_id: workloadId,
        recovery_point_id: rpId,
        target_id: targetId,
        requested_by: requestedBy,
        role: role === "Viewer" ? "BackupEngineer" : role,
        scenario_id: scenarioId,
        execute_immediately: !twoStep,
      };
      if (!twoStep) {
        payload.approved_by = approverName;
      }
      const ev = await api.requestRestore(payload);
      setSelectedEvidence(ev);
      await loadRestores();
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  const handleDecision = async (restoreId: string, decision: "APPROVE" | "REJECT") => {
    setLoading(true);
    setError(null);
    try {
      const ev = await api.approveRestore(restoreId, {
        approved_by: approverName,
        approver_role: "RecoveryApprover",
        decision,
        comment: `${decision} via RecoverReady UI`,
      });
      setSelectedEvidence(ev);
      await loadRestores();
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <form className="card" onSubmit={submitRestore}>
        <div className="card-title">
          <span>Controlled Synthetic Restore (Isolated Clean-Room + Four-Eyes)</span>
          <span className="badge badge-green">RR-SYNTHETIC Sandbox Only</span>
        </div>

        <div className="form-row" style={{ marginBottom: 12 }}>
          <div className="field">
            <label>Workload</label>
            <select className="select" value={workloadId} onChange={(e) => setWorkloadId(e.target.value)}>
              {workloads.map((w) => (
                <option key={w.workload_id} value={w.workload_id}>
                  {w.workload_id} — {w.workload_name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Scenario Guardrails</label>
            <select className="select" value={scenarioId} onChange={(e) => setScenarioId(e.target.value)}>
              {scenarios.map((s) => (
                <option key={s.scenario_id} value={s.scenario_id}>
                  {s.scenario_id} — {s.scenario_name}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Recovery Point</label>
            <select className="select" value={rpId} onChange={(e) => setRpId(e.target.value)}>
              {rps.slice(0, 20).map((rp) => (
                <option key={rp.recovery_point_id} value={rp.recovery_point_id}>
                  {rp.recovery_point_id} ({rp.trust_state ?? rp.integrity_status})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Destination Target</label>
            <select className="select" value={targetId} onChange={(e) => setTargetId(e.target.value)}>
              {targets.map((t) => (
                <option key={t.target_id} value={t.target_id}>
                  {t.target_id} — {t.target_name} ({t.target_type})
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="form-row">
          <div className="field">
            <label>Requested By (Requester)</label>
            <input
              className="input"
              value={requestedBy}
              onChange={(e) => setRequestedBy(e.target.value)}
              required
            />
          </div>
          <div className="field">
            <label>RecoveryApprover Identity (4-Eyes)</label>
            <input
              className="input"
              value={approverName}
              onChange={(e) => setApproverName(e.target.value)}
              required
            />
          </div>
          <div className="field">
            <label>Approval Workflow</label>
            <select
              className="select"
              value={twoStep ? "two_step" : "immediate"}
              onChange={(e) => setTwoStep(e.target.value === "two_step")}
            >
              <option value="two_step">2-Step: Request → Pending → Approver Sign-Off</option>
              <option value="immediate">1-Step: Dual-Control Immediate Sandbox Run</option>
            </select>
          </div>
          <div>
            <button className="btn btn-primary" type="submit" disabled={loading || !rpId}>
              <ShieldCheck size={14} /> {loading ? "Working..." : twoStep ? "Submit Restore Request" : "Execute Controlled Restore"}
            </button>
          </div>
        </div>
      </form>

      {error && <div className="alert alert-error">{error}</div>}

      <div className="grid-2">
        <div className="card">
          <div className="card-title">Controlled Restore Queue & History</div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Restore ID</th>
                  <th>Workload / RP → Target</th>
                  <th>Status</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {restores.length === 0 && (
                  <tr>
                    <td colSpan={4} style={{ color: "var(--text-muted)" }}>
                      No controlled restores submitted yet.
                    </td>
                  </tr>
                )}
                {restores.map((r) => (
                  <tr key={r.restore_id} onClick={() => setSelectedEvidence(r)} style={{ cursor: "pointer" }}>
                    <td className="mono">{r.restore_id}</td>
                    <td className="mono">
                      {r.workload_id} • {r.recovery_point_id} → {r.target_id}
                      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        req: {r.requested_by} {r.approved_by ? `• app: ${r.approved_by}` : ""}
                      </div>
                    </td>
                    <td><StatusBadge value={r.status} /></td>
                    <td>
                      {r.status === "PENDING_APPROVAL" ? (
                        <div style={{ display: "flex", gap: 6 }}>
                          <button
                            className="btn btn-primary"
                            style={{ padding: "4px 8px", fontSize: 11 }}
                            onClick={(ev) => {
                              ev.stopPropagation();
                              handleDecision(r.restore_id, "APPROVE");
                            }}
                          >
                            <CheckCircle2 size={12} /> Approve
                          </button>
                          <button
                            className="btn btn-danger"
                            style={{ padding: "4px 8px", fontSize: 11 }}
                            onClick={(ev) => {
                              ev.stopPropagation();
                              handleDecision(r.restore_id, "REJECT");
                            }}
                          >
                            <XCircle size={12} /> Reject
                          </button>
                        </div>
                      ) : (
                        <span className="mono">{r.hash_match ? "SHA-256 OK" : "View"}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>

        <div className="card">
          <div className="card-title">
            <span>Validation Evidence {selectedEvidence ? `— ${selectedEvidence.restore_id}` : ""}</span>
            {selectedEvidence && <StatusBadge value={selectedEvidence.status} />}
          </div>
          {selectedEvidence ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 12 }}>
              <div>
                <strong>Sandbox Mode:</strong> <span className="mono">{selectedEvidence.sandbox_mode}</span> •{" "}
                <strong>Watermark:</strong> <span className="mono">{selectedEvidence.watermark}</span>
              </div>
              <div>
                <strong>SHA-256 Before:</strong> <span className="mono">{selectedEvidence.sha256_before ?? "—"}</span>
              </div>
              <div>
                <strong>SHA-256 After:</strong> <span className="mono">{selectedEvidence.sha256_after ?? "—"}</span>
              </div>
              <div>
                <strong>Hash Match:</strong>{" "}
                <StatusBadge value={selectedEvidence.hash_match ? "PASSED" : selectedEvidence.status} /> •{" "}
                <strong>Elapsed:</strong> {selectedEvidence.elapsed_seconds}s
              </div>
              <div>
                <strong>Logs:</strong>
                <div className="pre-box" style={{ maxHeight: 160, marginTop: 4 }}>
                  {selectedEvidence.logs.join("\n")}
                </div>
              </div>
              <div>
                <strong>Checks Breakdown:</strong>
                <div className="pre-box" style={{ maxHeight: 180, marginTop: 4 }}>
                  {JSON.stringify(selectedEvidence.checks, null, 2)}
                </div>
              </div>
            </div>
          ) : (
            <div className="alert alert-info">Select or submit a controlled restore to inspect SHA-256 and DB integrity evidence.</div>
          )}
        </div>
      </div>
    </div>
  );
};
