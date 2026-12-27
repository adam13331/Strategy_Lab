import React from "react";
import { api, dur, fmt, pct } from "../../api";
import { Badge, ErrorBox, LineChart, Section } from "../../components";
import type { StressResult, StressRun, StressStageResult } from "../../types";
import { STAGE_KEYS, STAGE_SHORT, head, stageTone } from "./shared";

type StressCurve = {
  stage: string; label: string;
  points: { ts: string; equity: number }[];
};
type StressEquity = {
  strategy_id: string;
  baseline: { ts: string; equity: number; segment?: string }[];
  curves: StressCurve[];
  result: StressResult | null;
};

const METRIC_LABELS: Record<string, string> = {
  trades: "Trades", net_return: "Net return %", max_dd: "Max DD %",
  return_dd: "Return / DD", sharpe: "Sharpe", stagnation_days: "Stagnation days",
  profit_factor: "Profit factor", win_rate: "Win rate %", avg_trade: "Avg trade",
};

function CurveBlock({ title, subtitle, data, height = 220 }: {
  title: string; subtitle?: string;
  data: { ts: string; equity: number; segment?: string }[]; height?: number;
}) {
  return (
    <div className="param-card">
      <h3>{title}</h3>
      {subtitle && <div className="muted small" style={{ marginBottom: 6 }}>{subtitle}</div>}
      <LineChart data={data} height={height} label={title} />
    </div>
  );
}

function ValueCell({ value, unit }: { value: number; unit?: string }) {
  if (!Number.isFinite(value)) return <>—</>;
  const text = fmt(value, 2);
  return <>{unit === "%" ? `${text}%` : unit === "x" ? `${text}x` : text}</>;
}

/* A small status light instead of a word keeps each stage column narrow. */
function Light({ tone, label }: {
  tone: "good" | "bad" | "warn" | "neutral" | "accent"; label: string;
}) {
  return <span className={`light ${tone}`} role="img" aria-label={label} title={label} />;
}

/* Progress, survivor bank and the per-strategy stage verdict table. */
export function StressResults({ current, goBanks, onSendToMt5, query = "" }: {
  current: StressRun;
  goBanks?: (bankId?: string) => void;
  onSendToMt5?: (ids: string[]) => void;
  query?: string;
}) {
  // Strategies ticked here are handed to the MT5 parity backtester, which
  // opens with exactly this selection. Survivors are the default hand-off.
  const [selected, setSelected] = React.useState<string[]>([]);
  const [detailId, setDetailId] = React.useState<string | undefined>(undefined);
  const [detail, setDetail] = React.useState<StressEquity | null>(null);
  const [detailLoading, setDetailLoading] = React.useState(false);
  const [detailError, setDetailError] = React.useState<string | null>(null);
  const [archiving, setArchiving] = React.useState(false);
  const [archiveMsg, setArchiveMsg] = React.useState<string | null>(null);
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
  const q = query.trim().toLowerCase();
  const shownRows = q
    ? rows.filter((r) => String(r.strategy_id).toLowerCase().includes(q))
    : rows;

  // Click a row to load its original equity, the executed-stage curves and
  // the full stored verdict with checks and metrics.
  React.useEffect(() => {
    if (!detailId || !current.stress_id) { setDetail(null); return; }
    let alive = true;
    setDetailLoading(true);
    setDetailError(null);
    api.get<StressEquity>(
      `/api/stress/${encodeURIComponent(current.stress_id)}/strategies/${encodeURIComponent(detailId)}/equity`)
      .then((d) => { if (alive) setDetail(d); })
      .catch((e) => { if (alive) setDetailError(String(e)); })
      .finally(() => { if (alive) setDetailLoading(false); });
    return () => { alive = false; };
  }, [detailId, current.stress_id]);

  React.useEffect(() => {
    setDetailId(undefined);
    setArchiveMsg(null);
  }, [current.stress_id]);

  React.useEffect(() => { setArchiveMsg(null); }, [detailId]);

  async function savePermanent(id: string) {
    setDetailError(null); setArchiveMsg(null); setArchiving(true);
    try {
      const r = await api.post<any>(
        `/api/strategies/${encodeURIComponent(id)}/archive`,
        { bank_id: current.bank_id || null });
      setArchiveMsg(`Saved ${r.archive_id} permanently in the Hall of Fame bank ${r.bank_id}.`);
    } catch (e) { setDetailError(String(e)); }
    finally { setArchiving(false); }
  }

  const detailRow = detailId ? rows.find((r) => r.strategy_id === detailId) : undefined;
  const verdict: StressResult | null = detail?.result || detailRow || null;
  const splitTs = React.useMemo(() => {
    const firstOos = detail?.baseline.find((p) => p.segment === "OOS");
    return firstOos?.ts;
  }, [detail]);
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
        <div className="table-wrap scroll-pane">
          <table className="table verdict-table">
            <thead><tr>
              <th />
              <th>Strategy</th><th className="light-col">Verdict</th><th className="num">Checks</th>
              {columns.map((k) => <th key={k} className="light-col" title={STAGE_SHORT[k]}>{STAGE_SHORT[k]}</th>)}
            </tr></thead>
            <tbody>
              {shownRows.map((r: StressResult) => {
                const failed = failedAt(r);
                return (
                  <tr key={r.strategy_id}
                    className={`clickable ${detailId === r.strategy_id ? "selected" : ""}`}
                    onClick={() => setDetailId(r.strategy_id)}
                    title="Open equity curves and metrics">
                    <td onClick={(e) => e.stopPropagation()}>
                      <input type="checkbox" checked={selected.includes(r.strategy_id)}
                        onChange={() => toggle(r.strategy_id)}
                        aria-label={`select ${r.strategy_id}`} />
                    </td>
                    <td className="mono">
                      <div>{r.strategy_id}</div>
                      {(r.metrics_is || r.metrics_oos) && (
                        <div className="muted" style={{ fontSize: 11 }}>
                          Gen: IS Sharpe {fmt(r.metrics_is?.sharpe ?? 0, 2)} ·
                          PF {fmt(r.metrics_is?.profit_factor ?? 0, 2)} ·
                          OOS Sharpe {fmt(r.metrics_oos?.sharpe ?? 0, 2)} ·
                          PF {fmt(r.metrics_oos?.profit_factor ?? 0, 2)}
                          {r.score != null && <> · score {fmt(r.score, 1)}</>}
                        </div>
                      )}
                    </td>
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
              {!shownRows.length && (
                <tr><td colSpan={13} className="muted">
                  {rows.length ? "No strategy matches the search." : "Waiting for the first verdict…"}
                </td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Section>

      {detailId && (
        <div className="detail">
          <div className="detail-head">
            <div>
              <div className="eyebrow">Stress detail</div>
              <h2 className="mono">{detailId}</h2>
            </div>
            <div className="head-actions">
              <button className="btn small" disabled={archiving}
                title="Save this strategy permanently in the Hall of Fame bank"
                onClick={() => savePermanent(detailId)}>
                {archiving ? "Saving…" : "Save permanent record"}
              </button>
              <button className="btn small" onClick={() => setDetailId(undefined)}>
                Close
              </button>
            </div>
          </div>
          {archiveMsg && <div className="callout">{archiveMsg}</div>}
          <ErrorBox error={detailError} />
          {detailLoading && !detail ? (
            <div className="empty">Loading equity and metrics…</div>
          ) : (
            <>
              <Section title="Equity curves"
                subtitle="Original strategy equity, then one representative curve for each stress stage that ran.">
                <div className="detail-grid">
                  <CurveBlock title="Original strategy"
                    subtitle="Generation run, IS and OOS segment."
                    data={detail?.baseline || []} height={260} />
                </div>
                {detail?.curves?.length ? (
                  <div style={{ display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", marginTop: 12 }}>
                    {detail.curves.map((c, i) => (
                      <CurveBlock key={`${c.stage}-${i}`}
                        title={STAGE_SHORT[c.stage] || c.stage}
                        subtitle={c.label}
                        data={c.points} />
                    ))}
                  </div>
                ) : (
                  <div className="callout" style={{ marginTop: 12 }}>
                    No stress equity curves stored for this strategy yet. Curves are saved when a stress run finishes a stage.
                  </div>
                )}
              </Section>

              <Section title="Metrics data"
                subtitle="Generation metrics, then every check and scenario summary for each stage.">
                {verdict && (
                  <>
                    <h3 className="subhead">Generation metrics</h3>
                    <table className="table metrics-table">
                      <thead><tr><th>Metric</th><th className="num">IS</th><th className="num">OOS</th></tr></thead>
                      <tbody>
                        {(Object.keys(METRIC_LABELS) as string[]).map((k) => {
                          const a = (verdict.metrics_is as any)?.[k];
                          const b = (verdict.metrics_oos as any)?.[k];
                          return (
                            <tr key={k}>
                              <td>{METRIC_LABELS[k]}</td>
                              <td className="num">{a == null ? "—" : fmt(a, 2)}</td>
                              <td className="num">{b == null ? "—" : fmt(b, 2)}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                    <div className="head-actions" style={{ margin: "8px 0 14px" }}>
                      <span className="muted">Verdict: <b>{verdict.survival ? "survived" : "failed"}</b> · checks passed {pct((verdict.pass_rate ?? 0) * 100, 0)}</span>
                    </div>
                    {STAGE_KEYS.map((k) => {
                      const s: StressStageResult | undefined = verdict.stages?.[k];
                      if (!s) return null;
                      const checks = s.checks || [];
                      const summary = (s.metrics || {}) as Record<string, any>;
                      const metricKeys = Object.keys(METRIC_LABELS).filter((m) => summary[m]);
                      return (
                        <div key={k} style={{ marginBottom: 16 }}>
                          <h3 className="subhead">
                            {s.label || STAGE_SHORT[k] || k}
                            <span className={`muted small`}> · {String(s.status || "").replace("_", " ")} · {s.tests_run ?? 0}/{s.tests_requested ?? 0} scenarios</span>
                          </h3>
                          {checks.length > 0 && (
                            <table className="table metrics-table">
                              <thead><tr><th>Check</th><th className="num">Value</th><th className="num">Threshold</th><th>Result</th></tr></thead>
                              <tbody>
                                {checks.map((c, i) => (
                                  <tr key={i}>
                                    <td className="mono">{c.name}</td>
                                    <td className="num"><ValueCell value={c.value} unit={c.unit} /></td>
                                    <td className="num">{c.op} <ValueCell value={c.threshold} unit={c.unit} /></td>
                                    <td>{c.passed ? "passed" : "failed"}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          )}
                          {metricKeys.length > 0 && (
                            <table className="table metrics-table" style={{ marginTop: 6 }}>
                              <thead><tr><th>Scenario metric</th><th className="num">p05</th><th className="num">Median</th><th className="num">p95</th></tr></thead>
                              <tbody>
                                {metricKeys.map((m) => (
                                  <tr key={m}>
                                    <td>{METRIC_LABELS[m]}</td>
                                    <td className="num">{fmt(summary[m]?.p05 ?? 0, 2)}</td>
                                    <td className="num">{fmt(summary[m]?.median ?? 0, 2)}</td>
                                    <td className="num">{fmt(summary[m]?.p95 ?? 0, 2)}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          )}
                          {checks.length === 0 && metricKeys.length === 0 && (
                            <div className="muted small">No metrics recorded for this stage.</div>
                          )}
                        </div>
                      );
                    })}
                  </>
                )}
                {!verdict && (
                  <div className="muted">This strategy has no stored stress verdict yet.</div>
                )}
              </Section>
            </>
          )}
        </div>
      )}
    </>
  );
}
