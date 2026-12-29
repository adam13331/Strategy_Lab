import React from "react";
import { fmt, pct } from "../../api";
import { DataTable, Section } from "../../components";
import type { WeightBound } from "./types";

export type PermanentStrategy = {
  strategy_id: string;
  archive_id?: string;
  name: string;
  symbol?: string | null;
  timeframe?: string | null;
  trades_count?: number;
  created_at?: string;
  archived_at?: string;
  metrics: {
    trades?: number;
    net_return?: number;
    max_dd?: number;
    return_dd?: number;
    sharpe?: number;
    profit_factor?: number;
    win_rate?: number;
    months?: number;
    start?: string;
    end?: string;
    initial_deposit?: number;
    symbol?: string;
    timeframe?: string;
  };
};

/* Permanent archived strategies, one row per strategy. These are frozen
   records saved from a bank with "Save permanent record". */
export function PermanentStrategies({ rows, loading, selected, onToggle,
  onSelectAll, onClear, bounds, onBound }: {
  rows: PermanentStrategy[];
  loading: boolean;
  selected: string[];
  onToggle: (id: string) => void;
  onSelectAll: () => void;
  onClear: () => void;
  bounds: Record<string, WeightBound>;
  onBound: (id: string, side: "min" | "max", value: number) => void;
}) {
  const boundInput = (id: string, side: "min" | "max") => (
    <input type="number" min={0} max={100} step={1}
      style={{ width: 72 }} className="mono"
      value={bounds[id]?.[side] ?? (side === "min" ? 0 : 100)}
      onClick={(e) => e.stopPropagation()}
      onChange={(e) => onBound(id, side, Number(e.target.value))} />
  );
  return (
    <Section title="Permanent strategies"
      subtitle="Pick the strategies to combine. Set a minimum and maximum weight for each strategy in percent; Compose shuffles weights inside these limits and compares the results.">
      <div className="head-actions" style={{ marginBottom: 12 }}>
        <button className="btn tiny" onClick={onSelectAll} disabled={!rows.length}>Select all</button>
        <button className="btn tiny" onClick={onClear} disabled={!rows.length}>Clear</button>
        <span className="muted small">{selected.length} of {rows.length} selected</span>
        <span className="muted small">Weight limits are percent of 100%.</span>
      </div>

      <DataTable<PermanentStrategy>
        rows={rows}
        rowKey={(r) => r.strategy_id}
        loading={loading}
        loadingText="Loading permanent strategies"
        empty={
          <div className="empty small">
            No permanent strategies yet. Open a bank, select a strategy, and press
            "Save permanent record" to add it here.
          </div>
        }
        columns={[
          { key: "pick", label: "", render: (r) => (
            <input type="checkbox" checked={selected.includes(r.strategy_id)}
              onChange={() => onToggle(r.strategy_id)} />) },
          { key: "name", label: "Strategy", render: (r) => (
            <span>
              <b>{r.name}</b><br />
              <span className="muted small mono">{r.strategy_id}</span>
            </span>) },
          { key: "symbol", label: "Symbol",
            render: (r) => r.metrics.symbol || r.symbol || "—" },
          { key: "timeframe", label: "TF",
            render: (r) => r.metrics.timeframe || r.timeframe || "—" },
          { key: "trades", label: "Trades", className: "mono",
            render: (r) => fmt(r.metrics.trades ?? r.trades_count, 0) },
          { key: "net_return", label: "Net", className: "mono",
            render: (r) => pct(r.metrics.net_return) },
          { key: "max_dd", label: "Max DD", className: "mono",
            render: (r) => pct(r.metrics.max_dd) },
          { key: "sharpe", label: "Sharpe", className: "mono",
            render: (r) => fmt(r.metrics.sharpe) },
          { key: "return_dd", label: "R/DD", className: "mono",
            render: (r) => fmt(r.metrics.return_dd) },
          { key: "months", label: "Months", className: "mono",
            render: (r) => fmt(r.metrics.months, 0) },
          { key: "min", label: "Min %", className: "num", render: (r) => (
            selected.includes(r.strategy_id) ? boundInput(r.strategy_id, "min")
              : <span className="muted">—</span>) },
          { key: "max", label: "Max %", className: "num", render: (r) => (
            selected.includes(r.strategy_id) ? boundInput(r.strategy_id, "max")
              : <span className="muted">—</span>) },
          { key: "archived_at", label: "Archived", className: "mono",
            render: (r) => String(r.archived_at || r.created_at || "").slice(0, 10) },
        ]}
      />
    </Section>
  );
}
