import React from "react";
import { Badge, Section } from "../../components";
import type { StressRun } from "../../types";

/* The stress runs as a compact horizontal slider: newest first, one row, so a
   long history never pushes the rest of the page down. */
export function StressRunList({ runs, selectedId, onSelect }: {
  runs: StressRun[]; selectedId?: string; onSelect: (id: string) => void;
}) {
  return (
    <Section title="Stress runs" subtitle="Newest first. Pick one to inspect its stage verdicts.">
      {runs.length === 0 ? (
        <div className="empty">No stress pipeline runs yet.</div>
      ) : (
        <div className="run-slider">
          {runs.map((r) => {
            const stats = (r.stats || {}) as any;
            return (
              <button key={r.stress_id}
                className={`run-card compact ${selectedId === r.stress_id ? "selected" : ""}`}
                onClick={() => onSelect(r.stress_id)}>
                <div>
                  <div className="mono small">{r.stress_id}</div>
                  <div className="muted small">
                    {stats.survivors ?? 0}/{stats.strategies_total ?? 0} survived
                  </div>
                </div>
                <div className="run-card-right">
                  <Badge tone={r.status === "completed" ? "good" : r.status === "running" ? "accent"
                    : r.status === "failed" ? "bad" : "neutral"}>{r.status}</Badge>
                </div>
              </button>
            );
          })}
        </div>
      )}
    </Section>
  );
}
