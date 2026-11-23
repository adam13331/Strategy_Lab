import React from "react";
import { fmt } from "../../api";
import { Badge, DataTable, Loading } from "../../components";
import type { BankStrategy } from "../../types";
import type { BuildResult } from "./types";

/* The bank's strategies with the export/compile actions and the compilation
   failures below the table. */
export function StrategyTable({ rows, rowsLoading, selected, setSelected, toggle,
  results, running, runTester, canTest, building, buildingPortfolio, canBuild,
  onBuild, onBuildPortfolio }: {
  rows: BankStrategy[];
  rowsLoading: boolean;
  selected: string[];
  setSelected: React.Dispatch<React.SetStateAction<string[]>>;
  toggle: (id: string) => void;
  results: BuildResult[];
  running: string | null;
  runTester: (strategyId: string) => void;
  canTest: boolean;
  building: boolean;
  buildingPortfolio: boolean;
  canBuild: boolean;
  onBuild: () => void;
  onBuildPortfolio: () => void;
}) {
  const failedLogs = results.filter((r) => !r.compiled);

  return (
    <>
      {rowsLoading && <Loading what="Loading bank" />}
      {!rowsLoading && rows.length === 0 && (
        <div className="empty small" style={{ marginTop: 12 }}>This bank has no strategies.</div>
      )}

      {rows.length > 0 && (
        <>
          <div className="head-actions" style={{ margin: "14px 0" }}>
            <button className="btn tiny"
              onClick={() => setSelected(rows.map((r) => r.strategy_id))}>Select all</button>
            <button className="btn tiny" onClick={() => setSelected([])}>Clear</button>
            <span className="muted small">{selected.length} selected</span>
            <button className="btn primary" style={{ marginLeft: "auto" }}
              onClick={onBuild}
              disabled={building || !canBuild}>
              {building ? "Exporting & compiling…" : "Export & compile"}
            </button>
            <button className="btn" onClick={onBuildPortfolio}
              title="One expert advisor that runs every selected strategy under its own magic number"
              disabled={buildingPortfolio || building || !canBuild}>
              {buildingPortfolio ? "Building portfolio…" : "Export one EA (portfolio)"}
            </button>
          </div>
          <DataTable<BankStrategy>
            rows={rows}
            rowKey={(r) => r.strategy_id}
            columns={[
              { key: "pick", label: "", render: (r) => (
                <input type="checkbox"
                  checked={selected.includes(r.strategy_id)}
                  onChange={() => toggle(r.strategy_id)} />) },
              { key: "strategy_id", label: "Strategy", className: "mono" },
              { key: "symbol", label: "Symbol" },
              { key: "timeframe", label: "TF" },
              { key: "sharpe", label: "OOS Sharpe", className: "mono",
                render: (r) => fmt(r.metrics_oos?.sharpe) },
              { key: "score", label: "Score", className: "mono",
                render: (r) => fmt(r.score) },
              { key: "ea", label: "EA", render: (r) => {
                const res = results.find((x) => x.strategy_id === r.strategy_id);
                return res
                  ? <Badge tone={res.compiled ? "good" : "bad"}>
                      {res.compiled ? "compiled" : "not compiled"}
                    </Badge>
                  : <span className="muted">—</span>;
              } },
              { key: "test", label: "", render: (r) => (
                <button className="btn tiny" onClick={() => runTester(r.strategy_id)}
                  disabled={running !== null || !canTest}>
                  {running === r.strategy_id ? "Starting…" : "Test"}
                </button>) },
            ]}
          />
        </>
      )}

      {failedLogs.length > 0 && (
        <div style={{ marginTop: 14 }}>
          {failedLogs.map((r) => (
            <div className="error-box" key={r.strategy_id} style={{ marginTop: 8 }}>
              <strong>{r.strategy_id}</strong>{" "}
              {r.error || `compilation failed${r.errors ? ` (${r.errors} errors)` : ""}`}
              {r.log && (
                <div className="mono small" style={{
                  whiteSpace: "pre-wrap", marginTop: 6,
                  maxHeight: 140, overflow: "auto",
                }}>{r.log}</div>
              )}
            </div>
          ))}
        </div>
      )}
    </>
  );
}
