import React from "react";
import { fmt, pct } from "../../api";
import { Badge, LineChart, Section } from "../../components";
import {
  METRICS, checkValue, scoreTone,
  type Composed, type Portfolio,
} from "./types";

function metricValue(p: Portfolio, key: string, isPct?: boolean, digits = 2) {
  const v = p.metrics[key];
  if (v === undefined || v === null) return "—";
  return isPct ? pct(v, digits) : fmt(v, digits);
}

/* The composed result: selection and correlation tables and one card per
   portfolio variant, including trade shuffle and the prop-firm simulation. */
export function PortfolioResults({ result, onExport, exporting }: {
  result: Composed;
  onExport?: (p: Portfolio) => void;
  exporting?: string | null;
}) {
  const excluded = result.strategies.filter((s) => !s.included);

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
        <Section title="Monthly P&L correlation"
          subtitle="Pairwise Pearson correlation of monthly returns for the selected strategies.">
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

      {result.portfolios.map((p) => (
        <Section key={p.id} title={p.label}
          right={
            <div className="head-actions">
              {result.best === p.id && <Badge tone="accent">best</Badge>}
              <Badge tone={p.profile.all_passed ? "good" : "warn"}>
                {p.profile.rules_passed}/{p.profile.rules_total} rules
              </Badge>
              <Badge tone={scoreTone(p.score)}>score {fmt(p.score, 1)}/100</Badge>
              {onExport && (
                <button className="btn small" disabled={exporting === p.id}
                  title="Download one chart-symbol multi-strategy MQ5 Expert Advisor with these weights"
                  onClick={() => onExport(p)}>
                  {exporting === p.id ? "Exporting…" : "Export MQ5"}
                </button>
              )}
            </div>
          }
          subtitle={`Exposure ${fmt(p.metrics.exposure ?? 1, 2)}× · ${p.metrics.trades ?? 0} trades across ${result.selected.length} strategies.`}>
          <div className="stat-grid">
            <div className="stat"><span className="stat-label">Net return</span>
              <span className="stat-value">{pct(p.metrics.net_return)}</span>
              <span className="stat-sub">{pct(p.metrics.ann_return)} annualised</span></div>
            <div className="stat"><span className="stat-label">Sharpe</span>
              <span className="stat-value">{fmt(p.metrics.sharpe)}</span>
              <span className="stat-sub">Sortino {fmt(p.metrics.sortino)}</span></div>
            <div className="stat"><span className="stat-label">Max drawdown</span>
              <span className="stat-value">{pct(p.metrics.max_dd)}</span>
              <span className="stat-sub">Return/DD {fmt(p.metrics.return_dd)}</span></div>
            <div className="stat"><span className="stat-label">Monthly win rate</span>
              <span className="stat-value">{pct(p.metrics.monthly_win_rate, 1)}</span>
              <span className="stat-sub">
                {pct(p.metrics.worst_month)} worst · {pct(p.metrics.best_month)} best
              </span></div>
          </div>

          <div className="stats4" style={{ marginTop: 10 }}>
            <div className="stat">
              <span className="stat-label">Trade-shuffle p95 drawdown</span>
              <span className="stat-value">{p.trade_shuffle?.valid ? pct(p.trade_shuffle.p95) : "—"}</span>
              <span className="stat-sub">
                {p.trade_shuffle?.valid
                  ? `p99 ${pct(p.trade_shuffle.p99)} · ${p.trade_shuffle.rounds} shuffles · ${p.trade_shuffle.trades} trades`
                  : "No trade file for shuffle"}
              </span>
            </div>
            <div className="stat">
              <span className="stat-label">Prop-firm pass rate</span>
              <span className="stat-value">{p.prop?.valid ? pct(p.prop.pass_rate, 1) : "—"}</span>
              <span className="stat-sub">
                {p.prop?.valid
                  ? `${p.prop.passed} / ${p.prop.rounds} simulated paths passed`
                  : "Not enough daily history"}
              </span>
            </div>
            <div className="stat">
              <span className="stat-label">Median days to pass</span>
              <span className="stat-value">
                {p.prop?.valid && p.prop.median_days_to_pass != null
                  ? fmt(p.prop.median_days_to_pass, 1) : "—"}
              </span>
              <span className="stat-sub">
                {p.prop ? `max ${p.prop.max_days} days · min ${p.prop.min_trading_days}` : "—"}
              </span>
            </div>
            <div className="stat">
              <span className="stat-label">Prop rule breaches</span>
              <span className="stat-value" style={{ fontSize: 15 }}>
                {p.prop?.valid
                  ? `${p.prop.failed_daily_loss} daily / ${p.prop.failed_total_loss} total / ${p.prop.timeout} timeout`
                  : "—"}
              </span>
              <span className="stat-sub">
                {p.prop
                  ? `target ${p.prop.profit_target_pct}% · daily ${p.prop.max_daily_loss_pct}% · total ${p.prop.max_total_loss_pct}%`
                  : "—"}
              </span>
            </div>
          </div>
          {onExport && (
            <p className="muted small" style={{ marginTop: 8 }}>
              Export builds one chart-symbol multi-strategy EA with these weights.
              Attach it to a single chart; every strategy trades that chart symbol.
            </p>
          )}

          <div className="two-col">
            <div>
              <h3 className="eyebrow">Metrics</h3>
              <div className="config-list">
                {METRICS.map((m) => (
                  <div key={m.key}>
                    <span>{m.label}</span>
                    <b className="mono">{metricValue(p, m.key, m.pct, m.digits ?? 2)}</b>
                  </div>
                ))}
              </div>
            </div>
            <div>
              <h3 className="eyebrow">Equity (monthly, base 100)</h3>
              {p.equity.length > 1
                ? <LineChart data={p.equity} height={210} label={p.label} />
                : <div className="empty small">Not enough history for a curve.</div>}
              <h3 className="eyebrow" style={{ marginTop: 14 }}>Weights</h3>
              <div className="chips">
                {Object.entries(p.weights).map(([sid, w]) => (
                  <Badge key={sid} tone="neutral">
                    {sid.slice(-8)} · {pct(w * 100, 1)}
                  </Badge>
                ))}
              </div>
            </div>
          </div>

          <h3 className="eyebrow" style={{ marginTop: 14 }}>
            {result.profile.label} metrics
          </h3>
          <table className="table">
            <thead>
              <tr><th>Metric</th><th>Portfolio</th><th>Threshold</th>
                <th>Points</th><th /></tr>
            </thead>
            <tbody>
              {p.profile.checks.map((c) => {
                const off = c.enabled === false || !(c.weight > 0);
                return (
                  <tr key={c.key} style={{ opacity: off ? 0.55 : 1 }}>
                    <td>{c.label}</td>
                    <td className="mono">{checkValue(c)}</td>
                    <td className="mono">{c.op} {fmt(c.threshold, 2)}{c.unit}</td>
                    <td className="mono">{off ? "—" : `${fmt(c.points, 1)}/${c.weight}`}</td>
                    <td>
                      {off
                        ? <span className="muted small">off</span>
                        : c.ok
                          ? <Badge tone="good">pass</Badge>
                          : <Badge tone="bad">breach</Badge>}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>

        </Section>
      ))}
    </>
  );
}
