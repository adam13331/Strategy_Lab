import React from "react";
import type { Config, Gates } from "./types";

/* One readable line per rejection key, with the threshold from the run config
   where one exists. Keys come from runner.reason_keys on the backend. */

type Row = { key: string; label: string; count: number; tone: string };

function gateLabel(segment: "is" | "oos", name: string, gates?: Gates): string {
  const prefix = segment === "is" ? "In-sample" : "Out-of-sample";
  const short = segment === "is" ? "IS" : "OOS";
  const g = gates;
  switch (name) {
    case "min_trades": return `${prefix} failed: trades below ${g?.min_trades ?? "?"}`;
    case "min_sharpe": return `${prefix} failed: ${short} Sharpe below ${g?.min_sharpe ?? "?"}`;
    case "stagnation": return `${prefix} failed: stagnation over ${g?.max_stagnation_days ?? "?"} days`;
    case "return_dd": return `${prefix} failed: ${short} return/DD below ${g?.min_return_dd ?? "?"}`;
    case "max_dd": return `${prefix} failed: ${short} drawdown over ${g?.max_drawdown_pct ?? "?"}%`;
    case "profit_factor": return `${prefix} failed: ${short} profit factor below ${g?.min_profit_factor ?? "?"}`;
    case "win_rate": return `${prefix} failed: ${short} win rate below ${g?.min_win_rate ?? "?"}%`;
    default: return `${prefix} failed: ${name}`;
  }
}

const RATIO_LABELS: Record<string, string> = {
  min_oos_is_net_return: "OOS/IS net return",
  min_oos_is_sharpe: "OOS/IS Sharpe",
  min_oos_is_return_dd: "OOS/IS return/DD",
  min_oos_is_profit_factor: "OOS/IS profit factor",
};

export function rejectionLabel(key: string, cfg?: Config): string {
  const acc = cfg?.acceptance;
  const qc = cfg?.split?.quick_checks;
  const div = acc?.diversification;
  const rob: any = (acc as any)?.robustness ?? {};
  if (key === "is" || key.startsWith("is:")) {
    return gateLabel("is", key.split(":")[1] || "", acc?.is_gates);
  }
  if (key.startsWith("oos:")) {
    return gateLabel("oos", key.split(":")[1] || "", acc?.oos_gates);
  }
  if (key.startsWith("ratio:")) {
    const field = key.split(":")[1] || "";
    const value = (acc as any)?.[field];
    return `Decay failed: ${RATIO_LABELS[field] || field} below ${value ?? "?"}`;
  }
  if (key === "two_windows:oos_halves") {
    return `OOS two-window failed: one half below ${acc?.min_oos_half_return ?? 0}%`;
  }
  if (key === "is:gate") return "In-sample failed: an acceptance gate";
  if (key === "oos:gate") return "Out-of-sample failed: an acceptance gate";
  if (key === "ratio:gate") return "Decay failed: an OOS/IS ratio";
  if (key === "quick:check") return "Cross-check failed";
  if (key === "robust:check") return "Robustness failed";
  if (key === "diversity:any") return "Diversity failed";
  switch (key) {
    case "no_trades": return "Rejected: no trades in IS or OOS";
    case "structural_duplicate": return "Duplicate: identical rules already tested";
    case "error": return "Rejected: backtest error";
    case "quick:starting_bar":
      return `Cross-check failed: later start bar (Sharpe drop over ${qc?.max_sharpe_drop_pct ?? 40}%)`;
    case "quick:cost_stress":
      return `Cross-check failed: higher costs (Sharpe drop over ${qc?.cost_max_sharpe_drop_pct ?? 50}% or not profitable)`;
    case "quick:skipped_trades":
      return `Cross-check failed: missed trades (net drop over ${qc?.skip_max_net_drop_pct ?? 50}%)`;
    case "diversity:correlation":
      return `Diversity failed: correlation with an accepted strategy over ${div?.max_correlation ?? 0.9}`;
    case "diversity:near_duplicate":
      return "Diversity failed: near duplicate of an accepted strategy";
    case "diversity:family_cap":
      return "Diversity failed: rule family limit reached";
    case "robust:parameter_profitable_pct":
      return `Robustness failed: parameter neighbours profitable below ${rob.min_parameter_profitable_pct ?? 60}%`;
    case "robust:parameter_median_sharpe_drop_pct":
      return `Robustness failed: parameter Sharpe drop over ${rob.max_parameter_sharpe_drop_pct ?? 40}%`;
    case "robust:pbo":
      return `Robustness failed: overfitting PBO over ${rob.max_pbo ?? 0.5}`;
    case "robust:reality_check_p":
      return `Robustness failed: reality-check p-value over ${rob.max_reality_check_p ?? 0.1}`;
    case "robust:cost_sharpe_drop_pct":
      return `Robustness failed: stress Sharpe drop over ${rob.max_cost_sharpe_drop_pct ?? 50}%`;
    case "robust:cost_profitable":
      return "Robustness failed: not profitable at higher costs";
    case "robust:shuffle_p95_dd_multiple":
      return `Robustness failed: shuffled drawdown over ${rob.max_shuffle_p95_dd_multiple ?? 2}x`;
    case "robust:walk_forward_efficiency":
      return `Robustness failed: walk-forward efficiency below ${rob.min_wf_efficiency ?? 0.25}`;
    case "robust:walk_forward_profitable_pct":
      return `Robustness failed: walk-forward profitable windows below ${rob.min_wf_profitable_pct ?? 50}%`;
    case "robust:walk_forward_windows":
      return "Robustness failed: no scored walk-forward windows";
    case "robust:deflated_sharpe":
      return `Robustness failed: deflated Sharpe below ${rob.min_deflated_sharpe ?? 0.5}`;
    case "robust:walk_forward":
      return "Robustness failed: walk-forward check error";
  }
  return key;
}

function toneFor(key: string): string {
  if (key.startsWith("is:") || key.startsWith("oos:") || key === "error") return "bad";
  if (key === "structural_duplicate") return "neutral";
  return "warn";
}

/* Older runs only stored funnel buckets. Turn those into rows so the single
   detailed panel still has something useful to show. */
export function funnelToReasons(funnel?: Record<string, number>): Record<string, number> {
  const f = funnel || {};
  const map: Record<string, string> = {
    structural_duplicate: "structural_duplicate",
    error: "error", is_fail: "is:gate", oos_fail: "oos:gate",
    ratio_fail: "ratio:gate", quick_fail: "quick:check",
    robust_fail: "robust:check", diversity: "diversity:any",
  };
  const out: Record<string, number> = {};
  Object.entries(map).forEach(([bucket, key]) => {
    const count = Number(f[bucket] || 0);
    if (count > 0) out[key] = count;
  });
  return out;
}

export function rejectionRows(reasons?: Record<string, number>, cfg?: Config): Row[] {
  return Object.entries(reasons || {})
    .filter(([, count]) => Number(count) > 0)
    .map(([key, count]) => ({
      key, label: rejectionLabel(key, cfg), count: Number(count),
      tone: toneFor(key),
    }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label));
}

export function RejectionsList({ reasons, config, funnel }: {
  reasons?: Record<string, number>; config?: Config;
  funnel?: Record<string, number>;
}) {
  const source = reasons && Object.keys(reasons).length ? reasons : funnelToReasons(funnel);
  const rows = rejectionRows(source, config);
  if (rows.length === 0) {
    return <p className="muted small">No rejected candidates yet.</p>;
  }
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <div className="reason-list">
      {rows.map((r) => (
        <div className="reason-row" key={r.key} title={r.key}>
          <span className="reason-label">{r.label}</span>
          <div className="funnel-track">
            <div className={`funnel-fill ${r.tone}`}
              style={{ width: `${Math.max(2, (r.count / max) * 100)}%` }} />
          </div>
          <b>{r.count.toLocaleString()}</b>
        </div>
      ))}
    </div>
  );
}

/* One compact outcome panel: progress, counts and the detailed rejection list
   together, so a run never shows the same numbers in two separate sections. */
export function RunOutcome({ reasons, funnel, config, accepted }: {
  reasons?: Record<string, number>; funnel?: Record<string, number>;
  config?: Config; accepted?: number;
}) {
  const source = reasons && Object.keys(reasons).length ? reasons : funnelToReasons(funnel);
  const rows = rejectionRows(source, config);
  const acceptedCount = Number(accepted || 0);
  if (rows.length === 0 && acceptedCount === 0) {
    return <p className="muted small">No candidates tested yet.</p>;
  }
  const max = Math.max(1, acceptedCount, ...rows.map((r) => r.count));
  return (
    <div className="reason-list">
      <div className="reason-row">
        <span className="reason-label">Accepted strategies</span>
        <div className="funnel-track">
          <div className="funnel-fill good"
            style={{ width: `${Math.max(acceptedCount > 0 ? 2 : 0, (acceptedCount / max) * 100)}%` }} />
        </div>
        <b>{acceptedCount.toLocaleString()}</b>
      </div>
      {rows.map((r) => (
        <div className="reason-row" key={r.key} title={r.key}>
          <span className="reason-label">{r.label}</span>
          <div className="funnel-track">
            <div className={`funnel-fill ${r.tone}`}
              style={{ width: `${Math.max(2, (r.count / max) * 100)}%` }} />
          </div>
          <b>{r.count.toLocaleString()}</b>
        </div>
      ))}
    </div>
  );
}
