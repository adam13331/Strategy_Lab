import React from "react";
import { fmt, pct } from "../../api";
import { Badge, LineChart, MonthlyHeatmap, Section } from "../../components";
import {
  METRICS, type Composed, type Portfolio,
} from "./types";

function metricValue(p: Portfolio, key: string, isPct?: boolean, digits = 2) {
  const v = p.metrics[key];
  if (v === undefined || v === null) return "—";
  return isPct ? pct(v, digits) : fmt(v, digits);
}

/* The composed result: selection, correlation, a comparison table of all
   shuffled weight sets, and the detail of the selected candidate. */
export function PortfolioResults({ result, onExport, exporting, onBacktest }: {
  result: Composed;
  onExport?: (p: Portfolio) => void;
  exporting?: string | null;
  onBacktest?: (p: Portfolio) => void;
}) {
  const excluded = result.strategies.filter((s) => !s.included);
  const ranked = React.useMemo(() => [...result.portfolios].sort((a, b) =>
    Number(b.metrics.sharpe ?? -1e9) - Number(a.metrics.sharpe ?? -1e9)),
    [result]);
  const [selectedId, setSelectedId] = React.useState(result.best);
  React.useEffect(() => { setSelectedId(result.best); }, [result]);
  const selected = result.portfolios.find((p) => p.id === selectedId)
    || ranked[0];
  const nameOf = React.useMemo(() => {
    const map: Record<string, string> = {};
    for (const s of result.strategies) map[s.strategy_id] = s.name || s.strategy_id;
    return map;
  }, [result]);

  return (
    <>
      <Section title="Selection"
        subtitle={`Monthly P&L from ${result.window.start} to ${result.window.end} (${result.window.months} months), correlation limit ${fmt(result.max_corr, 2)}.`}
        right={<Badge tone={result.avg_corr <= result.max_corr ? "good" : "warn"}>
          avg corr {fmt(result.avg_corr, 2)}</Badge>}>
        <table className="table">
          <thead>
            <tr><th>Strategy</th><th>Symbol</th><th>Months</th>
              <th>Monthly vol</th><th>Monthly win</th><th>Decision</th></tr>
          </thead>
          <tbody>
            {result.strategies.map((s) => (
              <tr key={s.strategy_id}>
                <td className="mono">{s.name || s.strategy_id}</td>
                <td>{s.symbol}</td>
                <td className="mono">{s.months || "—"}</td>
                <td className="mono">{s.months ? pct(s.monthly_vol) : "—"}</td>
                <td className="mono">{s.months ? pct(s.monthly_win_rate, 1) : "—"}</td>
                <td>
                  {s.included
                    ? <Badge tone="good">in portfolio</Badge>
                    : <span className="muted small">{s.reason}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {excluded.length > 0 && (
          <p className="muted small" style={{ marginTop: 8 }}>
            {excluded.length} strateg{excluded.length === 1 ? "y" : "ies"} excluded
            by the correlation limit or missing history.
          </p>
        )}
      </Section>

      {result.correlation.ids.length > 1 && (
        <Section title="Daily return correlation"
          subtitle="Pairwise Pearson correlation of daily returns for the selected strategies. Used by the selection step.">
          <div style={{ overflowX: "auto" }}>
            <table className="table">
              <thead>
                <tr>
                  <th />
                  {result.correlation.ids.map((id) => (
                    <th key={id} className="mono">{id.slice(-8)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {result.correlation.matrix.map((row, i) => (
                  <tr key={result.correlation.ids[i]}>
                    <td className="mono">{result.correlation.ids[i]}</td>
                    {row.map((v, j) => (
                      <td key={j} className="mono" style={{
                        background: v === null ? undefined
                          : `rgba(220, 38, 38, ${Math.min(0.45, Math.abs(v) * 0.45)})`,
                      }}>
                        {v === null ? "—" : fmt(v, 2)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>
      )}

      <Section title="Weight comparison"
        subtitle={`${result.portfolios.length} weight set${result.portfolios.length === 1 ? "" : "s"} inside the min/max limits, sorted by Sharpe ratio.${result.max_p95_dd ? ` p95 drawdown limit ${pct(result.max_p95_dd, 1)}.` : ""}${result.max_symbol_weight != null && result.max_symbol_weight < 1 ? ` Symbol weight limit ${pct(result.max_symbol_weight * 100, 0)}.` : ""}${result.benchmark?.valid ? ` Benchmark ${result.benchmark.symbol}.` : ""} Covariance shrinkage ${pct((result.covariance_shrinkage ?? 0) * 100, 1)}${result.oos_start ? ` · out-of-sample starts ${result.oos_start}` : ""}. Pick a row to see its detail, export it or run it in the MT5 Backtester.`}
        right={<Badge tone="accent">best Sharpe marked</Badge>}>
        <div className="table-wrap scroll-pane">
          <table className="table">
            <thead>
              <tr>
                <th className="num">#</th><th>Weight set</th>
                <th className="num">Sharpe</th><th className="num">OOS Sharpe</th>
                <th className="num">Net return</th>
                <th className="num">Max drawdown</th><th className="num">Return / DD</th>
                <th className="num">Prop pass</th><th className="num">Shuffle p95</th>
                <th className="num">Capacity</th><th />
              </tr>
            </thead>
            <tbody>
              {ranked.map((p, i) => (
                <tr key={p.id} onClick={() => setSelectedId(p.id)}
                  style={{ cursor: "pointer" }}>
                  <td className="num mono">{i + 1}</td>
                  <td>
                    {p.label}
                    {result.best === p.id && <> <Badge tone="accent">best</Badge></>}
                  </td>
                  <td className="num mono">{fmt(p.metrics.sharpe, 2)}</td>
                  <td className="num mono">{fmt(p.oos_metrics?.sharpe, 2)}</td>
                  <td className="num mono">{pct(p.metrics.net_return)}</td>
                  <td className="num mono">{pct(p.metrics.max_dd)}</td>
                  <td className="num mono">{fmt(p.metrics.return_dd, 2)}</td>
                  <td className="num mono">{p.prop?.valid ? pct(p.prop.pass_rate, 1) : "—"}</td>
                  <td className="num mono">{p.trade_shuffle?.valid ? pct(p.trade_shuffle.p95) : "—"}</td>
                  <td className="num mono">{p.capacity?.valid ? fmt(p.capacity.capacity_notional, 0) : "—"}</td>
                  <td>
                    <button className="btn small"
                      onClick={(e) => { e.stopPropagation(); setSelectedId(p.id); }}>
                      {selected?.id === p.id ? "Selected" : "Details"}
                    </button>
                  </td>
                </tr>
              ))}
              {!ranked.length && (
                <tr><td colSpan={11} className="muted">No weight set was generated.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </Section>

      {selected && (
        <Section key={selected.id} title={selected.label}
          right={
            <div className="head-actions">
              {result.best === selected.id && <Badge tone="accent">best Sharpe</Badge>}
              {onBacktest && (
                <button className="btn small"
                  title="Run this portfolio EA in the MT5 Backtester"
                  onClick={() => onBacktest(selected)}>
                  Test in MT5 Backtester
                </button>
              )}
              {onExport && (
                <button className="btn small" disabled={exporting === selected.id}
                  title="Download one multi-symbol multi-strategy MQ5 Expert Advisor with these weights"
                  onClick={() => onExport(selected)}>
                  {exporting === selected.id ? "Exporting…" : "Export MQ5"}
                </button>
              )}
            </div>
          }
          subtitle={`Exposure ${fmt(selected.metrics.exposure ?? 1, 2)}× · ${selected.metrics.trades ?? 0} trades across ${result.selected.length} strategies.`}>
          <div className="stat-grid">
            <div className="stat"><span className="stat-label">Net return</span>
              <span className="stat-value">{pct(selected.metrics.net_return)}</span>
              <span className="stat-sub">{pct(selected.metrics.ann_return)} annualised</span></div>
            <div className="stat"><span className="stat-label">Sharpe</span>
              <span className="stat-value">{fmt(selected.metrics.sharpe)}</span>
              <span className="stat-sub">Sortino {fmt(selected.metrics.sortino)}</span></div>
            <div className="stat"><span className="stat-label">Max drawdown</span>
              <span className="stat-value">{pct(selected.metrics.max_dd)}</span>
              <span className="stat-sub">Return/DD {fmt(selected.metrics.return_dd)}</span></div>
            <div className="stat"><span className="stat-label">Monthly win rate</span>
              <span className="stat-value">{pct(selected.metrics.monthly_win_rate, 1)}</span>
              <span className="stat-sub">
                {pct(selected.metrics.worst_month)} worst · {pct(selected.metrics.best_month)} best
              </span></div>
          </div>

          <div className="stats4" style={{ marginTop: 10 }}>
            <div className="stat">
              <span className="stat-label">Trade-shuffle p95 drawdown</span>
              <span className="stat-value">{selected.trade_shuffle?.valid ? pct(selected.trade_shuffle.p95) : "—"}</span>
              <span className="stat-sub">
                {selected.trade_shuffle?.valid
                  ? `p99 ${pct(selected.trade_shuffle.p99)} · ${selected.trade_shuffle.rounds} shuffles · ${selected.trade_shuffle.trades} trades`
                  : "No trade file for shuffle"}
                {Number(selected.metrics.p95_limit) > 0
                  ? ` · limit ${pct(Number(selected.metrics.p95_limit), 1)}${selected.metrics.p95_capped ? " (exposure scaled down)" : ""}`
                  : ""}
              </span>
            </div>
            <div className="stat">
              <span className="stat-label">Prop-firm pass rate</span>
              <span className="stat-value">{selected.prop?.valid ? pct(selected.prop.pass_rate, 1) : "—"}</span>
              <span className="stat-sub">
                {selected.prop?.valid
                  ? `${selected.prop.passed} / ${selected.prop.rounds} simulated paths passed`
                  : "Not enough daily history"}
              </span>
            </div>
            <div className="stat">
              <span className="stat-label">Median days to pass</span>
              <span className="stat-value">
                {selected.prop?.valid && selected.prop.median_days_to_pass != null
                  ? fmt(selected.prop.median_days_to_pass, 1) : "—"}
              </span>
              <span className="stat-sub">
                {selected.prop ? `max ${selected.prop.max_days} days · min ${selected.prop.min_trading_days}` : "—"}
              </span>
            </div>
            <div className="stat">
              <span className="stat-label">Prop rule breaches</span>
              <span className="stat-value" style={{ fontSize: 15 }}>
                {selected.prop?.valid
                  ? `${selected.prop.failed_daily_loss} daily / ${selected.prop.failed_total_loss} total / ${selected.prop.timeout} timeout`
                  : "—"}
              </span>
              <span className="stat-sub">
                {selected.prop
                  ? `target ${selected.prop.profit_target_pct}% · daily ${selected.prop.max_daily_loss_pct}% · total ${selected.prop.max_total_loss_pct}%`
                  : "—"}
              </span>
            </div>
          </div>

          <div className="two-col">
            <div>
              <h3 className="eyebrow">Metrics</h3>
              <div className="config-list">
                {METRICS.map((m) => (
                  <div key={m.key}>
                    <span>{m.label}</span>
                    <b className="mono">{metricValue(selected, m.key, m.pct, m.digits ?? 2)}</b>
                  </div>
                ))}
                {!!selected.oos_metrics && Object.keys(selected.oos_metrics).length > 0 && (
                  <>
                    <div><span>Out-of-sample Sharpe</span>
                      <b className="mono">{fmt(selected.oos_metrics.sharpe, 2)}</b></div>
                    <div><span>Out-of-sample net return</span>
                      <b className="mono">{pct(selected.oos_metrics.net_return)}</b></div>
                    <div><span>Out-of-sample max drawdown</span>
                      <b className="mono">{pct(selected.oos_metrics.max_dd)}</b></div>
                  </>
                )}
                {selected.metrics.diversification_ratio != null && (
                  <div><span>Diversification ratio</span>
                    <b className="mono">{fmt(selected.metrics.diversification_ratio, 2)}</b></div>
                )}
                {selected.metrics.alpha != null && (
                  <>
                    <div><span>Alpha (annualised)</span>
                      <b className="mono">{pct(selected.metrics.alpha, 2)}</b></div>
                    <div><span>Beta</span>
                      <b className="mono">{fmt(selected.metrics.beta, 2)}</b></div>
                    <div><span>Tracking error</span>
                      <b className="mono">{pct(selected.metrics.tracking_error, 2)}</b></div>
                    <div><span>Information ratio</span>
                      <b className="mono">{fmt(selected.metrics.information_ratio, 2)}</b></div>
                  </>
                )}
                {selected.capacity?.valid && (
                  <>
                    <div><span>Capacity ({pct((selected.capacity.participation_rate ?? 0.01) * 100, 2)} ADV)</span>
                      <b className="mono">{fmt(selected.capacity.capacity_notional, 0)}</b></div>
                    <div><span>Capacity limited by</span>
                      <b className="mono">{selected.capacity.limited_by || "—"}</b></div>
                  </>
                )}
              </div>
            </div>
            <div>
              <h3 className="eyebrow">Equity (monthly, base 100)</h3>
              {selected.equity.length > 1
                ? <LineChart data={selected.equity} height={260} label={selected.label} />
                : <div className="empty small">Not enough history for a curve.</div>}
              <h3 className="eyebrow" style={{ marginTop: 14 }}>Weights and risk contribution</h3>
              <table className="table">
                <thead><tr><th>Strategy</th><th className="num">Weight</th>
                  <th className="num">Risk share</th></tr></thead>
                <tbody>
                  {result.selected.map((sid) => (
                    <tr key={sid}>
                      <td>{nameOf[sid] || sid}</td>
                      <td className="num mono">{pct((selected.weights[sid] ?? 0) * 100, 1)}</td>
                      <td className="num mono">
                        {selected.risk_contribution?.[sid] != null
                          ? pct(selected.risk_contribution[sid] * 100, 1) : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="muted small" style={{ marginTop: 10 }}>
                Export builds one multi-symbol multi-strategy EA with these weights. Each strategy uses its own symbol.
                Test in MT5 Backtester runs the same portfolio EA in MetaTrader 5 and
                compares it trade by trade with the combined SQX engine.
              </p>
            </div>
          </div>
        </Section>
      )}
    {selected && (
      <Section title="Monthly profit heatmap"
        subtitle="Month-over-month profit % of the selected portfolio.">
        <MonthlyHeatmap equity={(selected.equity || []).map((e: any) => ({ ts: e.ts, value: e.equity }))} />
      </Section>
    )}
    </>
  );
}
