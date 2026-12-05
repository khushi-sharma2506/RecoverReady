import React from "react";

export function StatusBadge({ value }: { value?: string | null }) {
  const v = (value ?? "Unknown").trim();
  const upper = v.toUpperCase();
  let cls = "badge-muted";
  if (
    upper === "MET" ||
    upper === "TRUSTED" ||
    upper === "VERIFIED" ||
    upper === "CLEAN" ||
    upper === "COMPLETED" ||
    upper === "PASSED" ||
    upper === "SUCCESS" ||
    upper === "ALLOWED" ||
    upper === "HEALTHY"
  ) {
    cls = "badge-green";
  } else if (
    upper === "AT RISK" ||
    upper === "AT_RISK" ||
    upper === "WARNING" ||
    upper === "PENDING_APPROVAL" ||
    upper === "NOT_VERIFIED" ||
    upper === "NOT_SCANNED" ||
    upper === "EXPIRED"
  ) {
    cls = "badge-amber";
  } else if (
    upper === "FAILED" ||
    upper === "BLOCKED" ||
    upper === "CORRUPTED" ||
    upper === "UNTRUSTED" ||
    upper === "SUSPICIOUS" ||
    upper === "REJECTED" ||
    upper === "DENIED"
  ) {
    cls = "badge-red";
  }
  return <span className={`badge ${cls}`}>{v}</span>;
}
