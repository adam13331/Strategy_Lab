import React from "react";
import { fmt, pct } from "../../api";
import { Badge, LineChart, Section } from "../../components";
import {
  METRICS, breachSummary, checkValue, scoreTone,
  type Composed, type Portfolio,
} from "./types";

function MonthlyHeatmap({ years, values }:
  { years: number[]; values: (number | null)[][] }) {
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return (
    <div style={{ overflowX: "auto" }}>
      <table className="table">
        <thead>
          <tr><th>Year</th>{months.map((m) => <th key={m}>{m}</th>)}<th>Year</th></tr>
        </thead>
        <tbody>
          {years.map((year, i) => {
            const row = values[i] || [];
            let comp = 1;
            row.forEach((v) => { if (v !== null && v !== undefined) comp *= 1 + v / 100; });
            return (
              <tr key={year}>
                <td className="mono">{year}</td>
                {row.map((v, j) => (
                  <td key={j} className="mono" style={{
                    background: v === null || v === undefined ? undefined
                      : v >= 0
                        ? `rgba(34, 197, 94, ${Math.min(0.45, Math.abs(v) / 12 * 0.45)})`
                        : `rgba(239, 68, 68, ${Math.min(0.45, Math.abs(v) / 12 * 0.45)})`,
                  }}>
                    {v === null || v === undefined ? "—" : pct(v, 1)}
                  </td>
                ))}
                <td className="mono">{pct((comp - 1) * 100, 1)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function metricValue(p: Portfolio, key: string, isPct?: boolean, digits = 2) {
  const v = p.metrics[key];
  if (v === undefined || v === null) return "—";
  return isPct ? pct(v, digits) : fmt(v, digits);
}

/* The composed result: selection and correlation tables and one card per
   portfolio variant, including the prop-firm simulation. */
export function PortfolioResults({ result }: { result: Composed }) {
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
            {result.profile.label} checks
          </h3>
          <table className="table">
            <thead>
              <tr><th>Metric</th><th>Portfolio</th><th>Threshold</th>
                <th>Points</th><th /></tr>
            </thead>
            <tbody>
              {p.profile.checks.map((c) => (
                <tr key={c.key}>
                  <td>{c.label}</td>
                  <td className="mono">{checkValue(c)}</td>
                  <td className="mono">{c.op} {fmt(c.threshold, 2)}{c.unit}
                    {c.custom && <span className="muted small"> custom</span>}</td>
                  <td className="mono">{fmt(c.points, 1)}/{c.weight}</td>
                  <td>
                    {c.ok
                      ? <Badge tone="good">pass</Badge>
                      : <Badge tone="bad">breach</Badge>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          {p.challenge && (
            <>
              <h3 className="eyebrow" style={{ marginTop: 16 }}>
                Prop firm simulation
              </h3>
              <div className="stat-grid">
                {p.challenge.stages.map((s) => (
                  <div className="stat" key={s.id}>
                    <span className="stat-label">{s.label}</span>
                    <span className="stat-value">{pct(s.pass_rate, 1)}</span>
                    <span className="stat-sub">
                      {s.attempts} attempts{s.avg_days ? ` · ${fmt(s.avg_days, 1)} d avg` : ""}
                    </span>
                    <span className="stat-sub muted small">{breachSummary(s.breaches)}</span>
                  </div>
                ))}
              </div>
              <p className="muted small" style={{ marginTop: 8 }}>
                Overall pass rate {pct(p.challenge.overall_pass_rate, 1)} across
                {" "}{p.challenge.attempts} start dates · funded monthly mean
                {" "}{pct(p.challenge.monthly.mean)} (median {pct(p.challenge.monthly.median)},
                {" "}{pct(p.challenge.monthly.positive_pct, 1)} positive months) · best
                {" "}{pct(p.challenge.monthly.best)} / worst {pct(p.challenge.monthly.worst)}
                {" "}· est. payout {fmt(p.challenge.monthly.payout, 0)} per month at
                {" "}{pct(p.challenge.monthly.profit_split_pct, 0)} split
                on {fmt(result.base_balance, 0)}.
              </p>
              <h3 className="eyebrow" style={{ marginTop: 14 }}>
                Funded monthly returns
              </h3>
              <MonthlyHeatmap years={p.challenge.heatmap.years}
                values={p.challenge.heatmap.values} />
              <p className="muted small">
                The funded account trades the same curve, so these are the
                portfolio's compounded monthly returns; the payout estimate is
                the mean month × profit split.
              </p>
            </>
          )}
        </Section>
      ))}
    </>
  );
}
