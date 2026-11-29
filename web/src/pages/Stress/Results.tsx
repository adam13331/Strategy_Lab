import React from "react";
import { dur, fmt, pct } from "../../api";
import { Badge, ErrorBox, Section } from "../../components";
import type { StressResult, StressRun, StressStageResult } from "../../types";
import { STAGE_KEYS, STAGE_SHORT, head, stageTone } from "./shared";

/* A small status light instead of a word keeps each stage column narrow. */
function Light({ tone, label }: {
  tone: "good" | "bad" | "warn" | "neutral" | "accent"; label: string;
}) {
  return <span className={`light ${tone}`} role="img" aria-label={label} title={label} />;
}

/* Progress, survivor bank and the per-strategy stage verdict table. */
export function StressResults({ current, goBanks, onSendToMt5 }: {
  current: StressRun;
  goBanks?: (bankId?: string) => void;
  onSendToMt5?: (ids: string[]) => void;
}) {
  // Strategies ticked here are handed to the MT5 parity backtester, which
  // opens with exactly this selection. Survivors are the default hand-off.
  const [selected, setSelected] = React.useState<string[]>([]);
  const done = current.strategies_done ?? 0;
  const total = current.strategies_total ?? 0;
  const progress = total ? Math.min(100, (done / total) * 100) : 0;

  // Live snapshots carry only the latest verdicts (`recent`); the stored run
  // carries them all (`results`). Merge both so survivors show up as they are
  // decided and stay after the run finishes.
  const rows = React.useMemo(() => {
    const byId = new Map<string, StressResult>();
    for (const r of current.results || []) byId.set(r.strategy_id, r);
    for (const r of current.recent || []) {
      byId.set(r.strategy_id, {
        ...(byId.get(r.strategy_id) || {}), ...r,
      } as StressResult);
    }
    return [...byId.values()].sort((a, b) =>
      Number(b.survival) - Number(a.survival)
      || String(a.strategy_id).localeCompare(String(b.strategy_id)));
  }, [current.results, current.recent]);

  const columns = STAGE_KEYS.filter((k) => rows.some((r) => r.stages?.[k]));
  const survived = rows.filter((r) => r.survival).length;
  // Keep the ticks in step with the table: a strategy that is not listed
  // cannot be sent forward.
  const usable = selected.filter((id) => rows.some((r) => r.strategy_id === id));
  const toggle = (id: string) => setSelected((cur) =>
    cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]);

  /* The first stage the strategy failed, or "" when it has not failed. */
  const failedAt = (r: StressResult) => {
    for (const k of STAGE_KEYS) {
      const s: StressStageResult | undefined = r.stages?.[k];
      if (s && s.status === "failed") return STAGE_SHORT[k] || s.label || k;
    }
    return "";
  };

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
            <span>{dur(current.elapsed)}</span>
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
            <span className="stat-value">{current.survivors ?? survived}</span></div>
          <div className="stat"><span className="stat-label">Stages</span>
            <span className="stat-value">{current.stages_requested ?? columns.length}</span>
            <span className="stat-sub">enabled in this run</span></div>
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
        subtitle={`${survived} survived · ${rows.length} judged. Green passed, red failed, amber stopped, hollow not run; hover a light for the stage.`}>
        <div className="head-actions" style={{ marginBottom: 10 }}>
          <button className="btn small" disabled={!rows.length}
            onClick={() => setSelected(rows.filter((r) => r.survival).map((r) => r.strategy_id))}>
            Select survivors
          </button>
          <button className="btn small" disabled={!rows.length}
            onClick={() => setSelected(rows.map((r) => r.strategy_id))}>Select all</button>
          <button className="btn small" disabled={!selected.length}
            onClick={() => setSelected([])}>Clear</button>
          <span className="muted">{usable.length} selected</span>
          <button className="btn primary small" disabled={!usable.length || !onSendToMt5}
            onClick={() => onSendToMt5?.(usable)}>
            Send {usable.length || ""} to MT5 backtester
          </button>
        </div>
        <div className="table-wrap">
          <table className="table verdict-table">
            <thead><tr>
              <th />
              <th>Strategy</th><th className="light-col">Verdict</th><th className="num">Checks</th>
              {columns.map((k) => <th key={k} className="light-col" title={STAGE_SHORT[k]}>{STAGE_SHORT[k]}</th>)}
            </tr></thead>
            <tbody>
              {rows.map((r: StressResult) => {
                const failed = failedAt(r);
                return (
                  <tr key={r.strategy_id}>
                    <td>
                      <input type="checkbox" checked={selected.includes(r.strategy_id)}
                        onChange={() => toggle(r.strategy_id)}
                        aria-label={`select ${r.strategy_id}`} />
                    </td>
                    <td className="mono">{r.strategy_id}</td>
                    <td className="light-col">
                      <Light tone={r.survival ? "good" : "bad"}
                        label={r.survival ? "survived" : `failed at ${failed || "a stage"}`} />
                    </td>
                    <td className="num">{pct(r.pass_rate * 100, 0)}</td>
                    {columns.map((k) => {
                      const s: StressStageResult | undefined = r.stages?.[k];
                      return (
                        <td key={k} className="light-col">
                          <Light tone={s ? stageTone(s.status) : "neutral"}
                            label={`${STAGE_SHORT[k] || k}: ${s ? s.status.replace("_", " ") : "not run"}`} />
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
              {!rows.length && (
                <tr><td colSpan={13} className="muted">Waiting for the first verdict…</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Section>
    </>
  );
}
