import React from "react";
import { api, fmt, pct } from "../../api";
import { Badge, ErrorBox, Loading, Section } from "../../components";
import type { Mt5Detail as Mt5DetailType } from "../../types";

/* One strategy's parity payload: metric-by-metric similarity, the two equity
   curves on one calendar, and the aligned trade diff. */

function EquityCompare({ rows }: { rows: { ts: string; py: number; mt5: number }[] }) {
  const chart = React.useMemo(() => {
    if (!rows || rows.length < 2) return null;
    const W = 1000, H = 300, P = { l: 64, r: 16, t: 16, b: 30 };
    const step = Math.max(1, Math.floor(rows.length / 900));
    const pts = rows.filter((_, i) => i % step === 0 || i === rows.length - 1);
    const values = pts.flatMap((d) => [d.py, d.mt5]);
    let lo = Math.min(...values), hi = Math.max(...values);
    const pad = (hi - lo) * 0.08 || Math.max(1, Math.abs(hi) * 0.01);
    lo -= pad; hi += pad;
    const x = (i: number) => P.l + (i / Math.max(1, pts.length - 1)) * (W - P.l - P.r);
    const y = (v: number) => P.t + (1 - (v - lo) / Math.max(1e-9, hi - lo)) * (H - P.t - P.b);
    const line = (key: "py" | "mt5") =>
      pts.map((d, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(d[key]).toFixed(1)}`).join(" ");
    const grid = [0, 0.25, 0.5, 0.75, 1].map((f) => ({ y: y(lo + (hi - lo) * f), v: lo + (hi - lo) * f }));
    return { W, H, P, pts, line, grid, x, y };
  }, [rows]);

  if (!chart) return <div className="empty-chart">No equity data yet</div>;
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${chart.W} ${chart.H}`} role="img"
        aria-label="SQX and MT5 equity curves">
        {chart.grid.map((g, i) => (
          <g key={i}>
            <line x1={chart.P.l} x2={chart.W - chart.P.r} y1={g.y} y2={g.y}
              className="grid-line" />
            <text x={chart.P.l - 8} y={g.y + 3.5} textAnchor="end" className="axis">
              {g.v.toFixed(0)}
            </text>
          </g>
        ))}
        <path d={chart.line("py")} fill="none" stroke="var(--accent, #c8a35a)" strokeWidth={1.6} />
        <path d={chart.line("mt5")} fill="none" stroke="var(--text-muted, #8a8f98)"
          strokeWidth={1.4} strokeDasharray="4 3" />
        <text x={chart.P.l} y={chart.H - 8} className="axis">{chart.pts[0].ts}</text>
        <text x={chart.W - chart.P.r} y={chart.H - 8} textAnchor="end" className="axis">
          {chart.pts[chart.pts.length - 1].ts}
        </text>
      </svg>
      <div className="split-rail-legend">
        <span><b style={{ color: "var(--accent, #c8a35a)" }}>—</b> SQX engine</span>
        <span><b style={{ color: "var(--text-muted, #8a8f98)" }}>--</b> MT5 tester</span>
      </div>
    </div>
  );
}

const fmtNum = (v: any, digits = 2) =>
  v === null || v === undefined || Number.isNaN(Number(v))
    ? "—" : Number(v).toLocaleString(undefined, {
        minimumFractionDigits: digits, maximumFractionDigits: digits });

export function Mt5Detail({ runId, strategyId, onClose }: {
  runId: string; strategyId: string; onClose: () => void;
}) {
  const [detail, setDetail] = React.useState<Mt5DetailType | null>(null);
  const [lifecycle, setLifecycle] = React.useState<any | null>(null);
  const [archive, setArchive] = React.useState<any | null>(null);
  const [archiving, setArchiving] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    let alive = true;
    setDetail(null);
    setLifecycle(null);
    setArchive(null);
    api.get<Mt5DetailType>(`/api/mt5/backtest/${runId}/strategy/${strategyId}`)
      .then((d) => { if (alive) setDetail(d); })
      .catch((e) => { if (alive) setError(String(e)); });
    api.get<any>(`/api/strategies/${encodeURIComponent(strategyId)}/lifecycle`)
      .then((d) => { if (alive) setLifecycle(d); })
      .catch(() => {});
    return () => { alive = false; };
  }, [runId, strategyId]);

  async function saveRecord() {
    setArchiving(true); setError(null);
    try {
      const r = await api.post<any>(
        `/api/strategies/${encodeURIComponent(strategyId)}/archive`, {});
      setArchive(r);
      api.get<any>(`/api/strategies/${encodeURIComponent(strategyId)}/lifecycle`)
        .then((d) => setLifecycle(d)).catch(() => {});
    } catch (e) { setError(String(e)); }
    finally { setArchiving(false); }
  }

  if (error) return <ErrorBox error={error} />;
  if (!detail) return <Loading what="Loading parity detail" />;

  const parity = detail.parity || {};
  const summary = detail.summary || {};
  const counts = parity.counts || {};
  const metrics: any[] = Object.values(summary.metrics || {});
  const equity: { ts: string; py: number; mt5: number }[] = summary.equity || [];
  const mismatches: any[] = parity.mismatches || [];
  const rules = detail.rules;

  return (
    <div style={{ marginTop: 22 }}>
      <div className="section-head">
        <div>
          <h2 className="mono">{strategyId}</h2>
          <p>{detail.symbol} {detail.timeframe} · trade-by-trade comparison</p>
        </div>
        <div className="head-actions">
          {detail.verdict && (
            <Badge tone={detail.verdict === "pass" ? "good" : "bad"}>{detail.verdict}</Badge>
          )}
          <Badge tone="accent">similarity {pct(detail.similarity ?? null, 1)}</Badge>
          <button className="btn small" onClick={saveRecord} disabled={archiving}>
            {archiving ? "Saving…" : "Save permanent record"}
          </button>
          <button className="btn small" onClick={onClose}>Close</button>
        </div>
      </div>

      {archive && (
        <div className="callout">
          Saved <span className="mono">{archive.archive_id}</span> permanently
          {" "}and added to the Hall of Fame bank
          {" "}<span className="mono">{archive.bank_id}</span>.
        </div>
      )}
      {detail.error && <ErrorBox error={detail.error} />}
      {parity.message && <div className="callout">{parity.message}</div>}

      <Section title="Strategy rules"
        subtitle="Entry, exit and order rules from the stored strategy spec. The SQX engine and the exported MT5 EA both use this same rule set.">
        {rules ? (
          <>
            <div className="rules">
              {rules.long?.length > 0 && (
                <div><span className="rule-side long">LONG</span>
                  <ul>{rules.long.map((x, i) => <li key={i}>{x}</li>)}</ul></div>
              )}
              {rules.short?.length > 0 && (
                <div><span className="rule-side short">SHORT</span>
                  <ul>{rules.short.map((x, i) => <li key={i}>{x}</li>)}</ul></div>
              )}
              {rules.exits?.length > 0 && (
                <div><span className="rule-side exit">EXIT</span>
                  <ul>{rules.exits.map((x, i) => <li key={i}>{x}</li>)}</ul></div>
              )}
              {rules.exits_long?.length > 0 && (
                <div><span className="rule-side long">LONG EXIT</span>
                  <ul>{rules.exits_long.map((x, i) => <li key={i}>{x}</li>)}</ul></div>
              )}
              {rules.exits_short?.length > 0 && (
                <div><span className="rule-side short">SHORT EXIT</span>
                  <ul>{rules.exits_short.map((x, i) => <li key={i}>{x}</li>)}</ul></div>
              )}
            </div>
            <div className="exit-summary">
              <div><span>{rules.stop_loss}</span></div>
              <div><span>{rules.take_profit}</span></div>
              <div><span>{rules.trailing}</span></div>
              <div><span>Opposite signal: {rules.opposite_signal}</span></div>
              <div><span>Entry orders: {rules.orders}</span></div>
              <div><span>Max bars: {rules.max_bars}</span></div>
            </div>
          </>
        ) : (
          <div className="muted">No stored strategy spec was found for these rules.</div>
        )}
      </Section>

      <div className="stats4">
        <div className="stat"><span className="stat-label">Matched trades</span>
          <span className="stat-value">{counts.matched ?? "—"}</span>
          <span className="stat-sub">of {Math.max(counts.python ?? 0, counts.mt5 ?? 0)}</span></div>
        <div className="stat"><span className="stat-label">Missing in MT5</span>
          <span className="stat-value">{counts.missing_in_mt5 ?? "—"}</span></div>
        <div className="stat"><span className="stat-label">Extra in MT5</span>
          <span className="stat-value">{counts.extra_in_mt5 ?? "—"}</span></div>
        <div className="stat"><span className="stat-label">Equity correlation</span>
          <span className="stat-value">{pct(summary.equity_correlation ?? null, 1)}</span></div>
      </div>

      {lifecycle && (
        <Section title="Strategy lifetime"
          subtitle="Generation metrics, stress verdicts and MT5 parity kept together. Save the permanent record to reuse it in retest or MT5 runs.">
          <div className="stats4">
            <div className="stat"><span className="stat-label">Generation score</span>
              <span className="stat-value">{fmtNum(lifecycle.generation?.score, 1)}</span></div>
            <div className="stat"><span className="stat-label">IS / OOS Sharpe</span>
              <span className="stat-value">
                {fmtNum(lifecycle.generation?.metrics_is?.sharpe, 2)} /
                {" "}{fmtNum(lifecycle.generation?.metrics_oos?.sharpe, 2)}
              </span></div>
            <div className="stat"><span className="stat-label">Stress runs</span>
              <span className="stat-value">{lifecycle.stress?.length ?? 0}</span></div>
            <div className="stat"><span className="stat-label">MT5 checks</span>
              <span className="stat-value">{lifecycle.mt5?.length ?? 0}</span></div>
          </div>
          {!!(lifecycle.stress || []).length && (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table className="table">
                <thead><tr><th>Stress run</th><th>Status</th><th className="num">Survived</th><th className="num">Pass rate</th></tr></thead>
                <tbody>
                  {lifecycle.stress.map((s: any) => (
                    <tr key={s.stress_id + s.strategy_id}>
                      <td className="mono">{s.stress_name || s.stress_id}</td>
                      <td>{s.stress_status || "—"}</td>
                      <td className="num">{s.survival ? "yes" : "no"}</td>
                      <td className="num">{pct((s.pass_rate ?? 0) * 100, 1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>
      )}

      <Section title="Equity" subtitle="Daily balance rebuilt from each trade list.">
        <EquityCompare rows={equity} />
      </Section>

      <Section title="Metrics"
        subtitle="Similarity is min(MT5/SQX, SQX/MT5) as a percentage, on trade-derived metrics.">
        <div className="table-wrap">
          <table className="table">
            <thead><tr>
              <th>Metric</th><th className="num">SQX</th><th className="num">MT5</th>
              <th className="num">Similarity</th>
            </tr></thead>
            <tbody>
              {metrics.map((m) => (
                <tr key={m.label}>
                  <td>{m.label}</td>
                  <td className="num">{fmtNum(m.py)}</td>
                  <td className="num">{fmtNum(m.mt5)}</td>
                  <td className="num">
                    {m.similarity === null || m.similarity === undefined
                      ? "—" : pct(m.similarity, 1)}
                  </td>
                </tr>
              ))}
              {!metrics.length && (
                <tr><td colSpan={4} className="muted">No metrics were produced.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Section>

      <Section title="Trade alignment"
        subtitle={`Entry time ±${parity.tolerances?.entry_time_sec ?? "?"}s, price ±${parity.tolerances?.price_pips ?? "?"} pips, drift window ${parity.tolerances?.match_window_sec ?? "?"}s.`}>
        <div className="table-wrap">
          <table className="table">
            <thead><tr>
              <th>Entry</th><th>Side</th><th className="num">Entry dt (s)</th>
              <th className="num">Exit dt (s)</th><th className="num">Entry Δ pips</th>
              <th className="num">Exit Δ pips</th>
            </tr></thead>
            <tbody>
              {mismatches.map((m, i) => (
                <tr key={i}>
                  <td className="mono">{new Date(m.entry_ts * 1000).toISOString().slice(0, 16).replace("T", " ")}</td>
                  <td>{m.side}</td>
                  <td className="num">{m.entry_dt_sec}</td>
                  <td className="num">{m.exit_dt_sec}</td>
                  <td className="num">{fmt(m.entry_delta_pips, 2)}</td>
                  <td className="num">{fmt(m.exit_delta_pips, 2)}</td>
                </tr>
              ))}
              {!mismatches.length && (
                <tr><td colSpan={6} className="muted">
                  Every matched trade is inside the tolerances.
                </td></tr>
              )}
            </tbody>
          </table>
        </div>
        {!!(parity.side_flips || []).length && (
          <div className="callout" style={{ marginTop: 12 }}>
            Side flips: {parity.side_flips.length}
          </div>
        )}
      </Section>
    </div>
  );
}
