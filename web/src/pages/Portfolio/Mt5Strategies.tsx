import React from "react";
import { fmt, pct } from "../../api";
import { DataTable, Icon, Section } from "../../components";

export type Mt5Strategy = {
  strategy_id: string;
  name: string;
  symbol?: string | null;
  timeframe?: string | null;
  trades_count?: number;
  created_at?: string;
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

export type UploadError = { file: string; error: string };

/* Uploaded MT5 reports, one row per strategy. The table is the strategy bank
   of this page: every uploaded report is an individual, selectable strategy. */
export function Mt5Strategies({ rows, loading, selected, onToggle,
  onSelectAll, onClear, onUpload, onDelete, uploading, uploadErrors }: {
  rows: Mt5Strategy[];
  loading: boolean;
  selected: string[];
  onToggle: (id: string) => void;
  onSelectAll: () => void;
  onClear: () => void;
  onUpload: (files: File[]) => void;
  onDelete: (row: Mt5Strategy) => void;
  uploading: boolean;
  uploadErrors: UploadError[];
}) {
  return (
    <Section title="Strategies"
      subtitle="Upload one MT5 backtest HTML report per strategy. Metrics, every deal and the daily equity curve are read straight from the report.">
      <div className="head-actions" style={{ marginBottom: 12 }}>
        <label className="btn primary" style={{ cursor: uploading ? "default" : "pointer" }}>
          <Icon name="upload" /> {uploading ? "Uploading…" : "Upload MT5 reports"}
          <input type="file" multiple accept=".html,.htm" style={{ display: "none" }}
            disabled={uploading}
            onChange={(e) => {
              const files = Array.from(e.target.files || []);
              if (files.length) onUpload(files);
              e.target.value = "";
            }} />
        </label>
        <button className="btn tiny" onClick={onSelectAll} disabled={!rows.length}>Select all</button>
        <button className="btn tiny" onClick={onClear} disabled={!rows.length}>Clear</button>
        <span className="muted small">{selected.length} of {rows.length} selected</span>
      </div>

      {uploadErrors.length > 0 && (
        <div className="error-box" style={{ marginBottom: 12 }}>
          {uploadErrors.map((e, i) => (
            <div key={`${e.file}-${i}`}><b>{e.file}</b>: {e.error}</div>
          ))}
        </div>
      )}

      <DataTable<Mt5Strategy>
        rows={rows}
        rowKey={(r) => r.strategy_id}
        loading={loading}
        loadingText="Loading uploaded reports"
        empty={
          <div className="empty small">
            No MT5 reports yet. Upload the HTML report of a backtest to add it as a strategy.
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
            render: (r) => fmt(r.metrics.trades, 0) },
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
          { key: "created_at", label: "Uploaded", className: "mono",
            render: (r) => String(r.created_at || "").slice(0, 10) },
          { key: "delete", label: "", render: (r) => (
            <button className="btn tiny danger" onClick={() => onDelete(r)}>Delete</button>) },
        ]}
      />
    </Section>
  );
}
