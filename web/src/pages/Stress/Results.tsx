import React from "react";
import { fmt, pct } from "../../api";
import { Badge, ErrorBox, Section } from "../../components";
import type { StressResult, StressRun, StressStageResult } from "../../types";
import { STAGE_KEYS, STAGE_SHORT, head, stageTone } from "./shared";

/* Progress, survivor bank and the per-strategy stage verdict table. */
export function StressResults({ current, goBanks }: {
  current: StressRun;
  goBanks?: (bankId?: string) => void;
}) {
  const done = current.strategies_done ?? 0;
  const total = current.strategies_total ?? 0;
  const progress = total ? Math.min(100, (done / total) * 100) : 0;
  const columns = STAGE_KEYS.filter(
    (k) => (current.results || []).some((r) => r.stages?.[k]));

  return (
    <>
      <div className="run-hero">
        <div className="run-progress">
          <div className="run-progress-head">
            <Badge tone={current.status === "completed" ? "good"
              : current.status === "failed" ? "bad"
              : current.status === "stopped" ? "warn" : "accent"}>{current.status}</Badge>
            <span className="mono">{done} / {total} strategies</span>
          </div>
          <div className="progress"><div style={{ width: `${progress}%` }} /></div>
          <div className="run-sub">
            <span>{head(current.tests_run ?? 0)} / {head(current.tests_requested ?? 0)} scenarios</span>
            <span>{fmt(current.throughput ?? 0, 2)} / s</span>
            <span>{fmt(current.elapsed ?? 0, 0)} s</span>
            <span>{current.survivors ?? 0} survivors</span>
          </div>
          {current.current && (
            <div className="callout" style={{ marginTop: 12 }}>
              Testing <span className="mono">{current.current.strategy_id}</span>
              {current.current.stage && <> · stage {current.current.stage_index} · {current.current.stage}</>}
              {current.current.stage && <> · {current.current.stage_tests_run ?? 0} scenarios run</>}
            </div>
          )}
        </div>
        <div className="stats4">
          <div className="stat"><span className="stat-label">Strategies</span>
            <span className="stat-value">{total}</span></div>
          <div className="stat"><span className="stat-label">Survivors</span>
            <span className="stat-value">{current.survivors ?? 0}</span></div>
          <div className="stat"><span className="stat-label">Stages</span>
            <span className="stat-value">{current.stages_requested ?? 5}</span></div>
          <div className="stat"><span className="stat-label">Strategies left</span>
            <span className="stat-value">{Math.max(0, total - done)}</span></div>
        </div>
      </div>

      {current.error && <ErrorBox error={current.error} />}

      {current.bank_id && (
        <div className="callout" style={{ marginBottom: 18 }}>
          Survivors were written to bank <span className="mono">{current.bank_id}</span>
          {goBanks && (
            <button className="btn small" style={{ marginLeft: 12 }}
              onClick={() => goBanks(current.bank_id || undefined)}>Open bank</button>
          )}
        </div>
      )}

      <Section title="Strategy verdicts"
        subtitle="Sequential walk: a failed stage marks the remaining stages as not run.">
        <table className="table">
          <thead><tr>
            <th>Strategy</th><th>Verdict</th><th>Checks</th>
            {columns.map((k) => <th key={k}>{STAGE_SHORT[k]}</th>)}
          </tr></thead>
          <tbody>
            {(current.results || []).map((r: StressResult) => (
              <tr key={r.strategy_id}>
                <td className="mono">{r.strategy_id}</td>
                <td><Badge tone={r.survival ? "good" : "bad"}>
                  {r.survival ? "survived" : "failed"}</Badge></td>
                <td className="mono">{pct(r.pass_rate * 100, 0)}</td>
                {columns.map((k) => {
                  const s: StressStageResult | undefined = r.stages?.[k];
                  return <td key={k}>{s ? (
                    <Badge tone={stageTone(s.status)}>{s.status.replace("_", " ")}</Badge>
                  ) : <span className="muted">—</span>}</td>;
                })}
              </tr>
            ))}
            {!(current.results || []).length && (
              <tr><td colSpan={12} className="muted">Waiting for the first verdict…</td></tr>
            )}
          </tbody>
        </table>
      </Section>
    </>
  );
}
