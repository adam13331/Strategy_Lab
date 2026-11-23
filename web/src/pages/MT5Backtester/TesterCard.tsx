import React from "react";
import { fmt, pct } from "../../api";
import { Badge } from "../../components";
import {
  QUALITY, type Compare, type PortfolioResult, type TesterResult,
} from "./types";

/* The compiled portfolio EA result, if one was built. */
export function PortfolioBox({ portfolio }: { portfolio: PortfolioResult }) {
  return (
    <div className={portfolio.compiled ? "ok-box" : "error-box"}
      style={{ marginTop: 14 }}>
      <strong className="mono">{portfolio.expert}</strong>{" "}
      {portfolio.compiled
        ? `compiled from ${portfolio.strategies.length} strategies `
          + `(${portfolio.errors ?? 0} errors, ${portfolio.warnings ?? 0} warnings)`
        : portfolio.error || `compilation failed`
          + (portfolio.errors ? ` (${portfolio.errors} errors)` : "")}
      {portfolio.file && (
        <div className="mono small" style={{ marginTop: 4, wordBreak: "break-all" }}>
          {portfolio.file}
        </div>
      )}
      {!portfolio.compiled && portfolio.log && (
        <div className="mono small" style={{
          whiteSpace: "pre-wrap", marginTop: 6,
          maxHeight: 140, overflow: "auto",
        }}>{portfolio.log}</div>
      )}
    </div>
  );
}

/* The prepared tester run, the "check MT5 result" action and the SQX-vs-MT5
   comparison table once the report exists. */
export function TesterCard({ tester, comparing, onCheck, comparison }: {
  tester: TesterResult;
  comparing: boolean;
  onCheck: () => void;
  comparison: Compare | null;
}) {
  return (
    <>
      <div className="config-list" style={{ marginTop: 16 }}>
        <div><span>Expert</span><b className="mono">{tester.expert}</b></div>
        <div><span>Backtest quality</span>
          <b>{QUALITY.find((q) => q.value === tester.model)?.label || tester.model}</b></div>
        <div><span>Tester symbol</span>
          <b className="mono">{tester.symbol}
            {tester.symbol_known
              ? <Badge tone="good">in terminal</Badge>
              : <Badge tone="warn">unknown</Badge>}
          </b></div>
        <div><span>Timeframe (from strategy)</span>
          <b className="mono">{tester.timeframe}</b></div>
        <div><span>Period</span>
          <b className="mono">{tester.from} → {tester.to}</b></div>
        <div><span>Config</span>
          <b className="mono" style={{ wordBreak: "break-all" }}>{tester.config}</b></div>
        <div><span>Report</span>
          <b className="mono" style={{ wordBreak: "break-all" }}>{tester.report}</b></div>
        <div><span>Compiled (.ex5)</span>
          <b>{tester.compiled
            ? <Badge tone="good">yes</Badge>
            : <Badge tone="bad">no</Badge>}</b></div>
      </div>

      <div className="head-actions" style={{ marginTop: 14 }}>
        <button className="btn" onClick={onCheck} disabled={comparing}>
          {comparing ? "Reading report…" : "Check MT5 result"}
        </button>
        <span className="muted small">
          MT5 writes the report after the tester finishes; the SQX side is the
          strategy's out-of-sample metrics, so align the tester dates with it.
        </span>
      </div>

      {comparison?.ready && comparison.rows.length > 0 && (
        <div style={{ marginTop: 14 }}>
          <div className="head-actions" style={{ marginBottom: 8 }}>
            <Badge tone={comparison.similar_count >= comparison.compared - 1 ? "good" : "warn"}>
              {comparison.similar_count}/{comparison.compared} metrics within
              {" "}{Math.round(comparison.threshold * 100)}% of SQX
            </Badge>
            <span className="muted small mono" style={{ wordBreak: "break-all" }}>
              {comparison.report}
            </span>
          </div>
          <table className="table">
            <thead>
              <tr><th>Metric</th><th>SQX ({comparison.baseline.toUpperCase()})</th>
                <th>MT5</th><th>MT5 / SQX</th><th>Similarity</th><th /></tr>
            </thead>
            <tbody>
              {comparison.rows.map((r) => (
                <tr key={r.key}>
                  <td>{r.label}</td>
                  <td className="mono">{fmt(r.sqx)}</td>
                  <td className="mono">{fmt(r.mt5)}</td>
                  <td className="mono">{fmt(r.ratio)}</td>
                  <td className="mono">
                    {r.similarity === null ? "—" : pct(r.similarity * 100, 1)}
                  </td>
                  <td>
                    {r.similarity === null
                      ? <Badge tone="neutral">no data</Badge>
                      : r.within
                        ? <Badge tone="good">match</Badge>
                        : <Badge tone="bad">off</Badge>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
