import React, { useEffect, useState } from "react";
import { Download, ShieldCheck } from "lucide-react";
import { api } from "../api";
import type { AuditEntry, SimulationSummaryItem } from "../types";
import { StatusBadge } from "./StatusBadge";

interface Props {
  simulations: SimulationSummaryItem[];
}

export const ReportsAuditTab: React.FC<Props> = ({ simulations }) => {
  const [simId, setSimId] = useState(simulations[0]?.simulation_id ?? "");
  const [report, setReport] = useState<{
    simulation_id: string;
    sections: Record<string, unknown>;
    management_summary: Record<string, unknown>;
    markdown: string;
  } | null>(null);
  const [auditData, setAuditData] = useState<{
    total: number;
    head_hash: string;
    verification: { valid: boolean; checked_entries: number; reason: string };
    entries: AuditEntry[];
  } | null>(null);
  const [verifyMsg, setVerifyMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!simId && simulations.length > 0) {
      setSimId(simulations[0].simulation_id);
    }
  }, [simulations, simId]);

  useEffect(() => {
    if (!simId) return;
    api.getReport(simId).then(setReport).catch(() => {});
  }, [simId]);

  const loadAudit = () => {
    api.audit().then(setAuditData).catch(() => {});
  };

  useEffect(() => {
    loadAudit();
  }, []);

  const verifyChain = async () => {
    const res = await api.verifyAudit();
    setVerifyMsg(
      res.valid
        ? `VERIFIED: ${res.checked_entries} hash-chained audit entries intact (head ${res.head_hash.slice(0, 12)}...).`
        : `TAMPER DETECTED at seq=${res.broken_at_seq}: ${res.reason}`
    );
    loadAudit();
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="card">
        <div className="card-title">
          <span>15-Section Simulation Reports</span>
          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
            <select
              className="select"
              style={{ width: 280 }}
              value={simId}
              onChange={(e) => setSimId(e.target.value)}
            >
              {simulations.length === 0 && <option value="">No simulations run yet</option>}
              {simulations.map((s) => (
                <option key={s.simulation_id} value={s.simulation_id}>
                  {s.simulation_id} — {s.scenario_id} ({s.overall_verdict})
                </option>
              ))}
            </select>
            {simId && (
              <>
                <a className="btn" href={`/api/v1/reports/${simId}/json`} target="_blank" rel="noreferrer">
                  <Download size={13} /> JSON
                </a>
                <a className="btn" href={`/api/v1/reports/${simId}/html`} target="_blank" rel="noreferrer">
                  <Download size={13} /> HTML
                </a>
                <a className="btn" href={`/api/v1/reports/${simId}/markdown`} target="_blank" rel="noreferrer">
                  <Download size={13} /> Markdown
                </a>
              </>
            )}
          </div>
        </div>

        {report ? (
          <div className="pre-box" style={{ maxHeight: 360 }}>
            {report.markdown}
          </div>
        ) : (
          <div className="alert alert-info">Run a simulation first to generate and download its 15-section executive & technical report.</div>
        )}
      </div>

      <div className="card">
        <div className="card-title">
          <span>Tamper-Evident Hash-Chained Audit Log</span>
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            {auditData && (
              <StatusBadge value={auditData.verification.valid ? "PASSED" : "FAILED"} />
            )}
            <button className="btn btn-primary" onClick={verifyChain}>
              <ShieldCheck size={14} /> Verify Hash Chain
            </button>
          </div>
        </div>

        {verifyMsg && <div className="alert alert-info" style={{ marginBottom: 12 }}>{verifyMsg}</div>}

        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Seq</th>
                <th>Timestamp</th>
                <th>Actor / Role</th>
                <th>Action</th>
                <th>Resource</th>
                <th>Outcome</th>
                <th>SHA-256 Chain</th>
              </tr>
            </thead>
            <tbody>
              {(auditData?.entries ?? []).slice(0, 30).map((e) => (
                <tr key={e.seq}>
                  <td className="mono">{e.seq}</td>
                  <td className="mono">{new Date(e.timestamp).toISOString().replace("T", " ").slice(0, 19)}</td>
                  <td>
                    <strong>{e.actor}</strong>
                    <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{e.role}</div>
                  </td>
                  <td className="mono">{e.action}</td>
                  <td className="mono">{e.resource}</td>
                  <td><StatusBadge value={e.outcome} /></td>
                  <td className="mono" title={`prev: ${e.prev_hash}\nentry: ${e.entry_hash}`}>
                    {e.entry_hash.slice(0, 14)}…
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
