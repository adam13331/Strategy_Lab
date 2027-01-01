import React from "react";
import { api, fmt, pct } from "../../api";
import { Badge, ErrorBox, LineChart, Loading, MonthlyHeatmap, Section } from "../../components";
import type { Mt5Detail as Mt5DetailType } from "../../types";

/* One strategy's parity payload: metric-by-metric similarity, the two equity
   curves on one calendar, and the aligned trade diff. */

const MT5_SERIES = [
  { key: "py", label: "SQX engine", color: "#c8a35a" },
  { key: "mt5", label: "MT5 tester", color: "#8a8f98", dashed: true },
];

function EquityCompare({ rows }: { rows: { ts: string; py: number; mt5: number }[] }) {
  const data = React.useMemo(() => (rows || []).map((d) => ({
    ts: String(d.ts), py: d.py, mt5: d.mt5,
  })), [rows]);
  if (!rows || rows.length < 2) return <div className="empty-chart">No equity data yet</div>;
  return (
    <LineChart data={data} height={300} label="SQX and MT5 equity curves"
      series={MT5_SERIES} />
  );
}

const fmtNum = (v: any, digits = 2) =>
  v === null || v === undefined || Number.isNaN(Number(v))
    ? "—" : Number(v).toLocaleString(undefined, {
        minimumFractionDigits: digits, maximumFractionDigits: digits });

const safePct = (v: any, digits = 2) => {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  return Number.isFinite(n) ? pct(n, digits) : "—";
};

const safeTime = (ts: any) => {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return "—";
  const d = new Date(n * 1000);
  return Number.isNaN(d.getTime()) ? "—" : d.toISOString().slice(0, 16).replace("T", " ");
};

const listOf = (v: any): any[] => (Array.isArray(v) ? v : []);
const textOf = (v: any) =>
  v === null || v === undefined ? "—"
    : typeof v === "object" ? JSON.stringify(v) : String(v);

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
      .then((d) => {
        if (!alive) return;
        if (d) setDetail(d);
        else setError("No result for that strategy yet");
      })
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

  const parity = (detail.parity && typeof detail.parity === "object") ? detail.parity : {};
  const summary = (detail.summary && typeof detail.summary === "object") ? detail.summary : {};
  const counts = (parity.counts && typeof parity.counts === "object") ? parity.counts : {};
  const metrics: any[] = summary.metrics && typeof summary.metrics === "object"
    ? Object.values(summary.metrics).filter((m: any) => m && typeof m === "object")
    : [];
  const equity: { ts: string; py: number; mt5: number }[] = listOf(summary.equity);
  const mismatches: any[] = listOf(parity.mismatches)
    .filter((m: any) => m && typeof m === "object");
  const rules = (detail.rules && typeof detail.rules === "object") ? detail.rules : null;
  const longRules = listOf(rules?.long);
  const shortRules = listOf(rules?.short);
  const exitRules = listOf(rules?.exits);
  const exitLongRules = listOf(rules?.exits_long);
  const exitShortRules = listOf(rules?.exits_short);
  const stressRows = listOf(lifecycle?.stress);
  const archiveObj = (archive && typeof archive === "object") ? archive : null;
  const rawPortfolio = (summary as any).portfolio;
  const portfolio = (rawPortfolio && typeof rawPortfolio === "object")
    ? rawPortfolio as
      { label?: string; strategies?: string[]; weights?: Record<string, number>; exposure?: number }
    : undefined;
  const portfolioWeights = (portfolio?.weights && typeof portfolio.weights === "object")
    ? Object.entries(portfolio.weights) : [];

  return (
    <div style={{ marginTop: 22 }}>
      <div className="section-head">
        <div>
          <h2 className="mono">{portfolio?.label || (strategyId === "portfolio" ? "Portfolio run" : strategyId)}</h2>
          <p>{detail.symbol} {detail.timeframe} · trade-by-trade comparison
            {portfolio?.strategies?.length ? ` · ${portfolio.strategies.length} strategies` : ""}
          </p>
        </div>
        <div className="head-actions">
          {detail.verdict && (
            <Badge tone={detail.verdict === "pass" ? "good" : "bad"}>{detail.verdict}</Badge>
          )}
          <Badge tone="accent">similarity {safePct(detail.similarity, 1)}</Badge>
          <button className="btn small" onClick={saveRecord} disabled={archiving}>
            {archiving ? "Saving…" : "Save permanent record"}
          </button>
          <button className="btn small" onClick={onClose}>Close</button>
        </div>
      </div>

      {archiveObj && (
        <div className="callout">
          Saved <span className="mono">{String(archiveObj.archive_id ?? "")}</span> permanently
          {" "}and added to the Hall of Fame bank
          {" "}<span className="mono">{String(archiveObj.bank_id ?? "")}</span>.
        </div>
      )}
      {detail.error && <ErrorBox error={detail.error} />}
      {parity.message && <div className="callout">{parity.message}</div>}

      {portfolio && (
        <Section title="Portfolio composition"
          subtitle={`One multi-strategy EA with exposure ${fmt(portfolio.exposure ?? 1, 2)}×.`}>
          <div className="chips">
            {portfolioWeights.map(([sid, w]) => (
              <Badge key={sid} tone="neutral">
                {String(sid).slice(-8)} · {safePct((Number(w) || 0) * 100, 1)}
              </Badge>
            ))}
          </div>
        </Section>
      )}

      {!portfolio && <Section title="Strategy rules"
        subtitle="Entry, exit and order rules from the stored strategy spec. The SQX engine and the exported MT5 EA both use this same rule set.">
        {rules ? (
          <>
            <div className="rules">
              {longRules.length > 0 && (
                <div><span className="rule-side long">LONG</span>
                  <ul>{longRules.map((x, i) => <li key={i}>{textOf(x)}</li>)}</ul></div>
              )}
              {shortRules.length > 0 && (
                <div><span className="rule-side short">SHORT</span>
                  <ul>{shortRules.map((x, i) => <li key={i}>{textOf(x)}</li>)}</ul></div>
              )}
              {exitRules.length > 0 && (
                <div><span className="rule-side exit">EXIT</span>
                  <ul>{exitRules.map((x, i) => <li key={i}>{textOf(x)}</li>)}</ul></div>
              )}
              {exitLongRules.length > 0 && (
                <div><span className="rule-side long">LONG EXIT</span>
                  <ul>{exitLongRules.map((x, i) => <li key={i}>{textOf(x)}</li>)}</ul></div>
              )}
              {exitShortRules.length > 0 && (
                <div><span className="rule-side short">SHORT EXIT</span>
                  <ul>{exitShortRules.map((x, i) => <li key={i}>{textOf(x)}</li>)}</ul></div>
              )}
            </div>
            <div className="exit-summary">
              <div><span>{textOf(rules.stop_loss)}</span></div>
              <div><span>{textOf(rules.take_profit)}</span></div>
              <div><span>{textOf(rules.trailing)}</span></div>
              <div><span>Opposite signal: {textOf(rules.opposite_signal)}</span></div>
              <div><span>Entry orders: {textOf(rules.orders)}</span></div>
              <div><span>Max bars: {textOf(rules.max_bars)}</span></div>
            </div>
          </>
        ) : (
          <div className="muted">No stored strategy spec was found for these rules.</div>
        )}
      </Section>}

      <div className="stats4">
        <div className="stat"><span className="stat-label">Matched trades</span>
          <span className="stat-value">{counts.matched ?? "—"}</span>
          <span className="stat-sub">of {Math.max(counts.python ?? 0, counts.mt5 ?? 0)}</span></div>
        <div className="stat"><span className="stat-label">Missing in MT5</span>
          <span className="stat-value">{counts.missing_in_mt5 ?? "—"}</span></div>
        <div className="stat"><span className="stat-label">Extra in MT5</span>
          <span className="stat-value">{counts.extra_in_mt5 ?? "—"}</span></div>
        <div className="stat"><span className="stat-label">Equity correlation</span>
          <span className="stat-value">{safePct(summary.equity_correlation, 1)}</span></div>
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
          {stressRows.length > 0 && (
            <div className="table-wrap" style={{ marginTop: 12 }}>
              <table className="table">
                <thead><tr><th>Stress run</th><th>Status</th><th className="num">Survived</th><th className="num">Pass rate</th></tr></thead>
                <tbody>
                  {stressRows.map((s: any, i: number) => (
                    <tr key={String(s?.stress_id ?? i) + String(s?.strategy_id ?? "")}>
                      <td className="mono">{textOf(s?.stress_name || s?.stress_id)}</td>
                      <td>{textOf(s?.stress_status)}</td>
                      <td className="num">{s?.survival ? "yes" : "no"}</td>
                      <td className="num">{safePct((Number(s?.pass_rate) || 0) * 100, 1)}</td>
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

      <Section title="Monthly profit heatmap" subtitle="Month-over-month profit % (MT5 tester).">
        <MonthlyHeatmap equity={equity.map((e: any) => ({ ts: e.ts, value: e.mt5 }))} />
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
                    {safePct(m.similarity, 1)}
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
                  <td className="mono">{safeTime(m.entry_ts)}</td>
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
