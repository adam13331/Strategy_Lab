import React from "react";
import { Badge, Section } from "../../components";
import type { StressRun } from "../../types";

/* The list of stress pipeline runs, newest first as the API returns them. */
export function StressRunList({ runs, selectedId, onSelect }: {
  runs: StressRun[];
  selectedId?: string;
  onSelect: (id: string) => void;
}) {
  return (
    <Section title="Stress runs" subtitle="Select a run to inspect stage verdicts and survivors.">
      <div className="run-list">
        {runs.length === 0 && <div className="empty">No stress pipeline runs yet.</div>}
        {runs.map((r) => {
          const stats = (r.stats || {}) as any;
          return (
            <button key={r.stress_id}
              className={`run-card ${selectedId === r.stress_id ? "selected" : ""}`}
              onClick={() => onSelect(r.stress_id)}>
              <div>
                <div className="mono">{r.stress_id} <span className="muted">{r.name}</span></div>
                <div className="muted">source {r.source_run_id} · {String(r.created_at || "").slice(0, 19)}</div>
              </div>
              <div className="run-card-right">
                <Badge tone={r.status === "completed" ? "good" : r.status === "running" ? "accent"
                  : r.status === "failed" ? "bad" : "neutral"}>{r.status}</Badge>
                <span className="mono">{stats.survivors ?? 0}/{stats.strategies_total ?? 0} survived</span>
                {r.bank_id && <Badge tone="accent">{r.bank_id}</Badge>}
              </div>
            </button>
          );
        })}
      </div>
    </Section>
  );
}
