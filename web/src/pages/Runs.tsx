import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, dur, fmt, pct, perMin } from "../api";
import {
  Badge, Empty, ErrorBox, Icon, LineChart, Loading, PageHeader, Section, SplitRail,
} from "../components";
import { RunOutcome } from "../Rejections";
import type { Config, Gates, Metrics, RunInfo, StrategyDetail, StrategyRow } from "../types";

const REASONS: Record<number, string> = {
  1: "Stop loss", 2: "Take profit", 3: "Trailing", 4: "Exit signal",
  5: "Opposite signal", 6: "Session end", 7: "Max bars", 8: "OOS split", 9: "Data end",
};

type GridCol = {
  key: string; label: string; num?: boolean;
  sort?: string;                    // server sort key; absent = not sortable
  segment?: "is" | "oos" | "all";  // segment the filter reads from
  metric?: string;                  // metric the filter bounds; absent = not filterable
};

// One column spec drives the header controls and the body cells, so a column
// can never be sortable/filterable in the header and missing from the rows.
const GRID_COLS: GridCol[] = [
  { key: "strategy", label: "Strategy", sort: "strategy_id" },
  { key: "market", label: "Market", sort: "symbol" },
  { key: "side", label: "Side" },
  { key: "is_sharpe", label: "IS Sharpe", num: true, sort: "is_sharpe", segment: "is", metric: "sharpe" },
  { key: "is_t_score", label: "IS t", num: true, sort: "is_t_score", segment: "is", metric: "t_score" },
  { key: "is_return_dd", label: "IS R/DD", num: true, sort: "is_return_dd", segment: "is", metric: "return_dd" },
  { key: "is_profit_factor", label: "IS PF", num: true, sort: "is_profit_factor", segment: "is", metric: "profit_factor" },
  { key: "is_net_return", label: "IS net", num: true, sort: "is_net_return", segment: "is", metric: "net_return" },
  { key: "is_max_dd", label: "IS max DD", num: true, sort: "is_max_dd", segment: "is", metric: "max_dd" },
  { key: "is_win_rate", label: "IS win %", num: true, sort: "is_win_rate", segment: "is", metric: "win_rate" },
  { key: "is_stagnation", label: "IS stag.", num: true, sort: "is_stagnation_days", segment: "is", metric: "stagnation_days" },
  { key: "is_trades", label: "IS trades", num: true, sort: "is_trades", segment: "is", metric: "trades" },
  { key: "oos_sharpe", label: "OOS Sharpe", num: true, sort: "oos_sharpe", segment: "oos", metric: "sharpe" },
  { key: "oos_t_score", label: "OOS t", num: true, sort: "oos_t_score", segment: "oos", metric: "t_score" },
  { key: "oos_return_dd", label: "OOS R/DD", num: true, sort: "oos_return_dd", segment: "oos", metric: "return_dd" },
  { key: "oos_profit_factor", label: "OOS PF", num: true, sort: "oos_profit_factor", segment: "oos", metric: "profit_factor" },
  { key: "oos_net_return", label: "OOS net", num: true, sort: "oos_net_return", segment: "oos", metric: "net_return" },
  { key: "oos_max_dd", label: "OOS max DD", num: true, sort: "oos_max_dd", segment: "oos", metric: "max_dd" },
  { key: "oos_win_rate", label: "OOS win %", num: true, sort: "oos_win_rate", segment: "oos", metric: "win_rate" },
  { key: "oos_stagnation", label: "OOS stag.", num: true, sort: "oos_stagnation_days", segment: "oos", metric: "stagnation_days" },
  { key: "oos_trades", label: "OOS trades", num: true, sort: "oos_trades", segment: "oos", metric: "trades" },
  { key: "corr", label: "Corr", num: true, sort: "correlation_max", segment: "all", metric: "correlation_max" },
  { key: "score", label: "Score", num: true, sort: "score", segment: "all", metric: "score" },
];

const filterKey = (col: GridCol) => `${col.segment}:${col.metric}`;

function gridCell(r: StrategyRow, col: GridCol): React.ReactNode {
  switch (col.key) {
    case "strategy": return <span className="mono">{r.strategy_id}</span>;
    case "market": return <>{r.symbol} <span className="muted">{r.timeframe}</span></>;
    case "side": return r.direction;
    case "corr": return r.correlation_max == null ? "—" : fmt(r.correlation_max, 3);
    case "score": return fmt(r.score, 3);
  }
  if (!col.metric) return "";
  const metrics = col.segment === "is" ? r.metrics_is : r.metrics_oos;
  const value = (metrics as unknown as Record<string, number>)[col.metric];
  if (col.metric === "trades" || col.metric === "stagnation_days") return fmt(value, 0);
  if (col.metric === "win_rate") return pct(value, 1);
  if (col.metric === "net_return" || col.metric === "max_dd") return pct(value);
  return fmt(value);
}

const statusTone = (s: string) =>
  s === "completed" ? "good" : s === "failed" ? "bad" : s === "stopped" ? "warn" : "accent";

function download(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

function MetricsTable({ isMetrics, oos }: { isMetrics: Metrics; oos: Metrics }) {
  const rows: { l: string; k: keyof Metrics; f?: (n: number | undefined) => string }[] = [
    { l: "Trades", k: "trades", f: (n) => fmt(n, 0) },
    { l: "Net return", k: "net_return", f: (n) => pct(n) },
    { l: "Max drawdown", k: "max_dd", f: (n) => pct(n) },
    { l: "Return / max DD", k: "return_dd" },
    { l: "Sharpe", k: "sharpe" },
    { l: "T-score (whole)", k: "t_score" },
    { l: "T-score (entry)", k: "t_entry" },
    { l: "T-score (exit)", k: "t_exit" },
    { l: "Stagnation (days)", k: "stagnation_days", f: (n) => fmt(n, 0) },
    { l: "Profit factor", k: "profit_factor" },
    { l: "Win rate", k: "win_rate", f: (n) => pct(n, 1) },
    { l: "Avg trade", k: "avg_trade" },
  ];
  return (
    <>
      <table className="table metrics-table">
        <thead>
          <tr>
            <th>Metric</th><th className="num">IS</th>
            <th className="num">OOS</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const f = r.f ?? ((n: number | undefined) => fmt(n));
            return (
              <tr key={r.k}>
                <td>{r.l}</td>
                <td className="num">{f(isMetrics[r.k])}</td>
                <td className="num">{f(oos[r.k])}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="muted" style={{ fontSize: 12, marginTop: 6 }}>
        T-score = mean / (std / sqrt(trades)). |T| &gt; 2 means about 95% confidence
        the edge is not luck. Entry and exit scores compare fills with the average
        price during each trade.
      </p>
    </>
  );
}

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

const rng = (min?: number, max?: number, step?: number) =>
  min === undefined || max === undefined ? "—"
    : `${fmt(min, 0)}–${fmt(max, 0)}${step ? ` · step ${fmt(step, 2)}` : ""}`;

function policyValue(p?: any): string {
  if (!p) return "—";
  if (p.mode === "never") return "off";
  if (p.mode === "always" || p.mode === "use") {
    return p.type === "atr"
      ? `ATR ${rng(p.atr_period_min, p.atr_period_max, p.atr_period_step)} × ${rng(p.atr_mult_min, p.atr_mult_max, p.atr_mult_step)}`
      : `${rng(p.pips_min, p.pips_max, p.pips_step)} pips`;
  }
  return p.mode || "—";
}

type ParamRow = { label: string; value: React.ReactNode };

function ParamList({ rows }: { rows: ParamRow[] }) {
  return (
    <div className="config-list">
      {rows.map((r) => (
        <div key={r.label}><span>{r.label}</span><b>{r.value}</b></div>
      ))}
    </div>
  );
}

function ParamCard({ title, children, wide }: {
  title: string; children: React.ReactNode; wide?: boolean;
}) {
  return (
    <div className={`param-card ${wide ? "wide" : ""}`}>
      <h3>{title}</h3>
      {children}
    </div>
  );
}

/* A run stores the whole config it was started with; this panel spells it out
   so a finished generation can be read back without guessing. */
function RunParameters({ cfg }: { cfg: Config }) {
  const enabled = Object.entries(cfg.indicators || {}).filter(([, s]) => s.enabled);
  const qc = cfg.split?.quick_checks;
  const orders = cfg.orders;
  const gateRows = (g?: Gates): ParamRow[] => [
    { label: "Min trades", value: fmt(g?.min_trades, 0) },
    { label: "Min Sharpe", value: fmt(g?.min_sharpe) },
    { label: "Max stagnation", value: `${fmt(g?.max_stagnation_days, 0)} d` },
    { label: "Min return / DD", value: fmt(g?.min_return_dd) },
    { label: "Max drawdown", value: pct(g?.max_drawdown_pct) },
    { label: "Min profit factor", value: fmt(g?.min_profit_factor) },
    { label: "Min win rate", value: pct(g?.min_win_rate, 1) },
  ];

  return (
    <details className="param-details">
      <summary>
        <span>Generation parameters</span>
        <span className="muted">
          {cfg.symbols?.join(", ")} · {cfg.timeframe} · {cfg.direction} · target {fmt(cfg.target_accepted, 0)}
        </span>
      </summary>
      <div className="param-grid">
        <ParamCard title="Universe">
          <ParamList rows={[
            { label: "Symbols", value: cfg.symbols?.join(", ") || "—" },
            { label: "Timeframe", value: cfg.timeframe },
            { label: "Direction", value: cfg.direction },
            { label: "Opposite signal", value: cfg.opposite_signal },
            { label: "Entry rules", value: cfg.rules ? `${cfg.rules.entry.min}-${cfg.rules.entry.max}` : "-" },
            { label: "Exit rules", value: cfg.rules ? `${cfg.rules.exit.min}-${cfg.rules.exit.max}` : "-" },
          ]} />
        </ParamCard>
        <ParamCard title="Search">
          <ParamList rows={[
            { label: "Target accepted", value: fmt(cfg.target_accepted, 0) },
            { label: "OOS share", value: pct(cfg.oos_pct, 0) },
            { label: "Seed", value: fmt(cfg.seed, 0) },
            { label: "Quality", value: cfg.quality ?? cfg.generation_quality ?? "—" },
            { label: "Precision", value: cfg.precision ?? cfg.generation_precision ?? "—" },
            { label: "Model", value: fmt(cfg.model ?? cfg.generation_model, 0) },
          ]} />
        </ParamCard>
        <ParamCard title="Exits">
          <ParamList rows={[
            { label: "Stop loss", value: policyValue(cfg.stop_loss) },
            { label: "Take profit", value: policyValue(cfg.take_profit) },
            { label: "Trailing", value: policyValue(cfg.trailing) },
            { label: "Order types", value: orders?.types?.join(", ") || "—" },
            { label: "Max orders", value: fmt(orders?.max_orders, 0) },
            { label: "Order distance", value: orders?.distance_type === "atr"
              ? `ATR ${rng(orders?.atr_period_min, orders?.atr_period_max, orders?.atr_period_step)} × ${rng(orders?.atr_mult_min, orders?.atr_mult_max, orders?.atr_mult_step)}`
              : `${rng(orders?.pips_min, orders?.pips_max, orders?.pips_step)} pips` },
            { label: "Expiry", value: `${rng(orders?.expiry_bars_min, orders?.expiry_bars_max, orders?.expiry_bars_step)} bars` },
          ]} />
        </ParamCard>
        <ParamCard title="Risk">
          <ParamList rows={[
            { label: "Sizing", value: cfg.risk?.sizing === "risk_percent"
              ? `risk ${pct(cfg.risk?.risk_percent, 2)}` : `${fmt(cfg.risk?.fixed_lot, 2)} lots` },
            { label: "Leverage", value: `1:${fmt(cfg.risk?.leverage, 0)}` },
            { label: "Balance", value: fmt(cfg.risk?.balance, 0) },
            { label: "Spread", value: `${fmt(cfg.risk?.spread_pips, 1)} pips` },
            { label: "Commission", value: fmt(cfg.risk?.commission_per_lot, 2) },
            { label: "Slippage", value: `${fmt(cfg.risk?.slippage_pips, 1)} pips` },
          ]} />
        </ParamCard>
        <ParamCard title="Session">
          <ParamList rows={[
            { label: "Hours", value: `${fmt(cfg.session?.start_hour, 0)}:00–${fmt(cfg.session?.end_hour, 0)}:00` },
            { label: "Days", value: (cfg.session?.days || []).map((d) => DAY_NAMES[d]).join(" ") || "—" },
            { label: "Close at end", value: cfg.session?.close_at_end ? "yes" : "no" },
          ]} />
        </ParamCard>
        <ParamCard title="Acceptance · in-sample">
          <ParamList rows={gateRows(cfg.acceptance?.is_gates)} />
        </ParamCard>
        <ParamCard title="Acceptance · out-of-sample">
          <ParamList rows={gateRows(cfg.acceptance?.oos_gates)} />
        </ParamCard>
        <ParamCard title="OOS / IS decay floors">
          <ParamList rows={[
            { label: "Net return", value: fmt(cfg.acceptance?.min_oos_is_net_return) },
            { label: "Sharpe", value: fmt(cfg.acceptance?.min_oos_is_sharpe) },
            { label: "Return / DD", value: fmt(cfg.acceptance?.min_oos_is_return_dd) },
            { label: "Profit factor", value: fmt(cfg.acceptance?.min_oos_is_profit_factor) },
          ]} />
        </ParamCard>
        <ParamCard title="Split & cross-checks">
          <ParamList rows={[
            { label: "Purge", value: `${fmt(cfg.split?.purge_days, 0)} d` },
            { label: "Quick checks", value: qc?.enabled ? "on" : "off" },
            { label: "Start-bar offsets", value: fmt(qc?.start_bar_offsets, 0) },
            { label: "Cost multiplier", value: fmt(qc?.cost_multiplier, 2) },
            { label: "Skipped trades", value: pct(qc?.skip_trade_pct, 1) },
          ]} />
        </ParamCard>
        <ParamCard title={`Indicators · ${enabled.length} enabled`} wide>
          {enabled.length > 0 ? (
            <div className="config-list">
              {enabled.map(([id, setting]) => (
                <div key={id}>
                  <span className="mono">{id}</span>
                  <b className="wrap">
                    {Object.entries(setting.params || {}).map(([name, p]) =>
                      `${name} ${fmt(p.min, 0)}–${fmt(p.max, 0)}`).join(" · ") || "fixed"}
                  </b>
                </div>
              ))}
            </div>
          ) : <p className="muted small">No indicators enabled.</p>}
        </ParamCard>
      </div>
    </details>
  );
}

export function RunsPage({ runs, runId, setRunId, selectedId, setSelectedId, refreshRuns, openStrategy, goGenerate, onProof, onSendToStress }: {
  runs: RunInfo[]; runId?: string; setRunId: (id: string) => void;
  selectedId?: string; setSelectedId: (id?: string) => void;
  refreshRuns: () => Promise<void>; openStrategy: (id: string) => void;
  goGenerate: () => void;
  onProof?: (id: string) => void;
  onSendToStress?: (ids: string[]) => void;
}) {
  const [run, setRun] = useState<RunInfo | null>(null);
  const [rows, setRows] = useState<StrategyRow[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [detail, setDetail] = useState<StrategyDetail | null>(null);
  const [equity, setEquity] = useState<{ ts: string; equity: number; segment?: string }[]>([]);
  const [trades, setTrades] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [packBusy, setPackBusy] = useState(false);
  const [archiving, setArchiving] = useState(false);
  const [archiveMsg, setArchiveMsg] = useState<string | null>(null);
  // The table header carries both controls: clicking a label sorts on that
  // column, the caret opens a min/max range for it. Each IS/OOS column keeps its
  // own segment and metric, so the filters are independent. An empty bound is
  // "no limit" on that side.
  const [sortKey, setSortKey] = useState(() => {
    try { return localStorage.getItem("runs.sortKey") || "score"; }
    catch { return "score"; }
  });
  const [order, setOrder] = useState<"asc" | "desc">(() => {
    try { return localStorage.getItem("runs.order") === "asc" ? "asc" : "desc"; }
    catch { return "desc"; }
  });
  const [filters, setFilters] = useState<Record<string, { min: string; max: string }>>(() => {
    try {
      const raw = localStorage.getItem("runs.filters");
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch { return {}; }
  });
  const [openFilter, setOpenFilter] = useState<string | null>(null);
  const [checks, setChecks] = useState<string[]>([]);
  // Columns the user hid from the accepted table. Stored per browser so the
  // chosen layout survives a reload.
  const [hiddenCols, setHiddenCols] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem("runs.hiddenCols");
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter((k: unknown) => typeof k === "string") : [];
    } catch { return []; }
  });
  const [openCols, setOpenCols] = useState(false);
  const colsMenuRef = useRef<HTMLDivElement>(null);
  const limit = 50;

  useEffect(() => {
    try { localStorage.setItem("runs.hiddenCols", JSON.stringify(hiddenCols)); } catch { /* ignore */ }
  }, [hiddenCols]);

  useEffect(() => {
    try { localStorage.setItem("runs.filters", JSON.stringify(filters)); } catch { /* ignore */ }
  }, [filters]);

  useEffect(() => {
    try {
      localStorage.setItem("runs.sortKey", sortKey);
      localStorage.setItem("runs.order", order);
    } catch { /* ignore */ }
  }, [sortKey, order]);

  useEffect(() => {
    if (!openCols) return;
    const onDown = (e: MouseEvent) => {
      if (colsMenuRef.current && !colsMenuRef.current.contains(e.target as Node)) setOpenCols(false);
    };
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [openCols]);

  const visibleCols = useMemo(
    () => GRID_COLS.filter((c) => !hiddenCols.includes(c.key)),
    [hiddenCols]);

  function toggleCol(key: string) {
    setHiddenCols((prev) => {
      if (prev.includes(key)) return prev.filter((k) => k !== key);
      if (GRID_COLS.length - prev.length <= 1) return prev;
      return [...prev, key];
    });
  }

  const selected = runs.find((r) => r.run_id === runId);
  const status = run?.status ?? selected?.status ?? "—";

  useEffect(() => {
    if (!runId) { setRun(null); return; }
    let alive = true;
    setLoading(true);
    const fetchRun = () => api.get<RunInfo>(`/api/runs/${runId}`)
      .then((r) => {
        if (!alive) return;
        setRun(r);
        if (!["queued", "running", "stopping"].includes(r.status)) refreshRuns();
      })
      .catch((e) => { if (alive) setError(String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    fetchRun();
    const timer = setInterval(() => {
      if (["queued", "running", "stopping"].includes(run?.status ?? "")) fetchRun();
    }, 2500);
    return () => { alive = false; clearInterval(timer); };
  }, [runId, run?.status]);

  useEffect(() => {
    if (!runId) return;
    setOffset(0);
  }, [runId]);

  /* ``silent`` polls the list without touching the spinner or the error box,
     so a live run can refresh it in the background. */
  const loadRows = useCallback((silent = false) => {
    if (!runId) { setRows([]); setTotal(0); return () => {}; }
    let alive = true;
    if (!silent) { setLoading(true); setError(null); }
    const q = new URLSearchParams({
      run_id: runId, limit: String(limit), offset: String(offset), sort: sortKey, order,
    });
    Object.entries(filters).forEach(([key, band]) => {
      if (band.min === "" && band.max === "") return;
      q.append("filter", `${key}:${band.min}:${band.max}`);
    });
    api.get<any>(`/api/strategies?${q.toString()}`)
      .then((r) => { if (alive) { setRows(r.items); setTotal(r.total); } })
      .catch((e) => { if (alive && !silent) setError(String(e)); })
      .finally(() => { if (alive && !silent) setLoading(false); });
    return () => { alive = false; };
  }, [runId, offset, sortKey, order, filters]);

  useEffect(() => loadRows(), [loadRows, status]);

  // A new accepted strategy shows up on its own: the list is re-read while the
  // run is producing, so the page never has to be left and re-entered.
  useEffect(() => {
    if (!runId || !["queued", "running", "stopping"].includes(status)) return;
    const timer = setInterval(() => { loadRows(true); }, 2500);
    return () => clearInterval(timer);
  }, [runId, status, loadRows]);

  useEffect(() => {
    setArchiveMsg(null);
    if (!selectedId) { setDetail(null); setEquity([]); setTrades([]); return; }
    let alive = true;
    setLoading(true); setError(null);
    Promise.all([
      api.get<StrategyDetail>(`/api/strategies/${selectedId}`),
      api.get<any[]>(`/api/strategies/${selectedId}/equity`),
      api.get<any[]>(`/api/strategies/${selectedId}/trades?limit=500`),
    ]).then(([d, e, t]) => {
      if (!alive) return;
      setDetail(d); setEquity(e); setTrades(t);
    }).catch((e) => { if (alive) setError(String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [selectedId]);

  const filtered = useMemo(() => {
    if (!query) return rows;
    const q = query.toLowerCase();
    return rows.filter((r) => r.strategy_id.toLowerCase().includes(q) ||
      r.symbol.toLowerCase().includes(q) || r.direction.includes(q));
  }, [rows, query]);

  const splitTs = useMemo(() => equity.find((e) => e.segment === "OOS")?.ts, [equity]);

  const activeFilters = useMemo(
    () => Object.values(filters).filter((b) => b.min !== "" || b.max !== "").length,
    [filters]);

  function toggleSort(key: string) {
    setOffset(0);
    if (sortKey === key) setOrder(order === "asc" ? "desc" : "asc");
    else { setSortKey(key); setOrder("desc"); }
  }

  function setBound(key: string, side: "min" | "max", value: string) {
    setOffset(0);
    setFilters((prev) => {
      const band = prev[key] ?? { min: "", max: "" };
      return { ...prev, [key]: { ...band, [side]: value } };
    });
  }

  function clearFilters() {
    setOffset(0);
    setFilters({});
  }

  async function stop() {
    if (!runId) return;
    try { await api.post(`/api/runs/${runId}/stop`); }
    catch (e) { setError(String(e)); }
  }

  // A stopped or interrupted run keeps its accepted strategies and its
  // attempt history, so resuming continues from there instead of starting over.
  async function resume() {
    if (!runId) return;
    setError(null);
    try {
      await api.post(`/api/runs/${runId}/resume`);
      setRun(await api.get<RunInfo>(`/api/runs/${runId}`));
      await refreshRuns();
    } catch (e) { setError(String(e)); }
  }

  async function exportEa(id: string) {
    setError(null);
    try {
      const r = await fetch(`/api/strategies/${id}/export-ea`);
      if (!r.ok) throw new Error(await r.text());
      download(await r.blob(), `${id}.mq5`);
    } catch (e) { setError(String(e)); }
  }
  async function exportIndicators() {
    setError(null); setPackBusy(true);
    try {
      const r = await fetch("/api/indicators/export");
      if (!r.ok) throw new Error(await r.text());
      download(await r.blob(), "SQX_indicators.zip");
    } catch (e) { setError(String(e)); }
    finally { setPackBusy(false); }
  }
  async function exportJson(id: string) {
    setError(null);
    try {
      const r = await fetch(`/api/strategies/${id}/export`);
      if (!r.ok) throw new Error(await r.text());
      const data = await r.json();
      download(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }), `${id}.json`);
    } catch (e) { setError(String(e)); }
  }
  async function savePermanent(id: string) {
    setError(null); setArchiveMsg(null); setArchiving(true);
    try {
      const r = await api.post<any>(`/api/strategies/${encodeURIComponent(id)}/archive`, {});
      setArchiveMsg(`Saved ${r.archive_id} permanently in the Hall of Fame bank ${r.bank_id}.`);
    } catch (e) { setError(String(e)); }
    finally { setArchiving(false); }
  }

  const accepted = run?.accepted ?? run?.stats?.accepted ?? 0;
  const target = run?.target ?? run?.stats?.target ?? run?.config?.target_accepted ?? 0;
  const attempts = run?.attempts ?? run?.stats?.attempts ?? 0;
  const funnel = run?.funnel ?? run?.stats?.funnel ?? {};
  const rejected = Math.max(0, attempts - accepted);
  const progress = target ? Math.min(100, (accepted / target) * 100) : 0;
  const live = ["queued", "running", "stopping"].includes(status);
  const canResume = !live && ["stopped", "interrupted", "failed"].includes(status)
    && (!target || accepted < target);
  const cfg = run?.config ?? selected?.config;
  const oosShare = cfg?.oos_pct ?? 40;

  if (!runs.length) {
    return (
      <div className="page">
        <PageHeader title="Runs" description="Every generation, its funnel and the strategies it kept." />
        <Empty title="No runs yet">Configure a generation to start the first search.</Empty>
        <div style={{ marginTop: 12 }}>
          <button className="btn primary" onClick={goGenerate}>Configure a generation</button>
        </div>
      </div>
    );
  }

  return (
    <div className="page">
      <PageHeader title="Runs" description="One page per run: live progress, the funnel, and the strategies it kept."
        actions={
          <>
            <button className="btn small" onClick={exportIndicators} disabled={packBusy}
              title="Download the self-contained SQX_Indicators folder (SQX and MT5 indicator sources) for MQL5/Indicators">
              <Icon name="download" size={14} />{packBusy ? "Preparing…" : "Indicator pack"}
            </button>
            <select value={runId ?? ""} onChange={(e) => setRunId(e.target.value)}>
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.run_id} · {r.status} · {r.name || ""}
                </option>
              ))}
            </select>
            {live && <button className="btn danger" onClick={stop}>Stop run</button>}
            {canResume && (
              <button className="btn primary" onClick={resume}
                title="Continue this run from where it stopped">Resume run</button>
            )}
          </>
        } />
      <ErrorBox error={error} />

      {run && (
        <>
          <div className="run-progress run-outcome-panel">
            <div className="run-progress-head">
              <Badge tone={statusTone(status) as any}>{status}</Badge>
              <span className="mono">{fmt(accepted, 0)} / {fmt(target, 0)} accepted</span>
            </div>
            <div className="progress"><div style={{ width: `${progress}%` }} /></div>
            <div className="run-sub">
              <span>{fmt(attempts, 0)} tested</span>
              <span>{fmt(rejected, 0)} rejected</span>
              <span>{fmt(run.throughput ?? 0, 2)}/s</span>
              <span>{perMin(accepted, run.elapsed)} accepted/min</span>
              <span>{dur(run.elapsed)}</span>
              <span>{cfg?.timeframe} · {cfg?.symbols?.join(", ")}</span>
            </div>
            <SplitRail is={100 - oosShare} oos={oosShare} />
            <div style={{ marginTop: 16 }}>
              <div className="reason-head">
                <strong>Outcome by reason</strong>
                <span className="muted small">
                  Counted at the first check a candidate fails; cross-checks list each failed check.
                </span>
              </div>
              <RunOutcome reasons={run.reasons ?? run.stats?.reasons} funnel={funnel}
                config={cfg} accepted={accepted} />
            </div>
          </div>
          {run.error && <ErrorBox error={run.error} />}
        </>
      )}

      {cfg && <RunParameters cfg={cfg} />}

      <Section title="Accepted strategies"
        subtitle={activeFilters > 0
          ? `${total} match the filters of ${accepted} kept from run ${runId ?? "—"}`
          : `${total} kept from run ${runId ?? "—"}`}
        right={
          <div className="toolbar-right">
            {activeFilters > 0 && (
              <button className="btn ghost tiny" onClick={clearFilters}
                title="Remove every column filter">Clear filters ({activeFilters})</button>
            )}
            <div className="col-picker-wrap" ref={colsMenuRef}>
              <button className="btn tiny" onClick={() => setOpenCols((v) => !v)}
                title="Choose which columns to show">
                Columns ({visibleCols.length}/{GRID_COLS.length})
              </button>
              {openCols && (
                <div className="col-picker">
                  {GRID_COLS.map((col) => (
                    <label key={col.key} className="col-picker-item">
                      <input type="checkbox" checked={!hiddenCols.includes(col.key)}
                        onChange={() => toggleCol(col.key)} />
                      <span>{col.label}</span>
                    </label>
                  ))}
                  <div className="col-picker-actions">
                    <button className="btn tiny" onClick={() => setHiddenCols([])}>Show all</button>
                    <button className="btn tiny primary" onClick={() => setOpenCols(false)}>Done</button>
                  </div>
                </div>
              )}
            </div>
            {onSendToStress && checks.length > 0 && (
              <button className="btn tiny primary"
                title="Send the ticked strategies to the Validate page"
                onClick={() => { onSendToStress(checks); setChecks([]); }}>
                Send {checks.length} to stress tests
              </button>
            )}
            <input className="search" placeholder="Filter by id, symbol or side" value={query}
              onChange={(e) => setQuery(e.target.value)} />
            <button className="btn tiny" disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - limit))}>Prev</button>
            <span className="mono small muted">{offset + 1}–{Math.min(offset + limit, total)}</span>
            <button className="btn tiny" disabled={offset + limit >= total}
              onClick={() => setOffset(offset + limit)}>Next</button>
          </div>
        }>
        <div style={{ marginBottom: 12 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 6 }}>
            <strong>Minimum thresholds</strong>
            <span className="muted small">Set a minimum for any metric. Only matching strategies are shown.</span>
          </div>
          <div style={{ display: "grid", gap: 8,
            gridTemplateColumns: "repeat(auto-fit, minmax(118px, 1fr))" }}>
            {GRID_COLS.filter((col) => col.metric).map((col) => {
              const key = filterKey(col);
              const band = filters[key];
              return (
                <label key={key} style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                  <span className="muted" style={{ fontSize: 11 }}>{col.label}</span>
                  <input type="number" step="0.1" placeholder="any"
                    value={band?.min ?? ""}
                    onChange={(e) => setBound(key, "min", e.target.value)} />
                </label>
              );
            })}
          </div>
        </div>
        {loading && rows.length === 0 ? <Loading what="Loading strategies" /> : (
          <div className="table-wrap">
          <table className="table strategy-table strategy-table-fit">
            <thead>
              <tr>
                <th style={{ width: 28 }} />
                {visibleCols.map((col) => {
                  const key = filterKey(col);
                  const band = col.metric ? filters[key] : undefined;
                  const on = !!band && (band.min !== "" || band.max !== "");
                  return (
                    <th key={col.key} className={col.num ? "num" : undefined}>
                      <div className="th-inner">
                        {col.sort ? (
                          <button className="th-sort" onClick={() => toggleSort(col.sort!)}
                            title={`Sort by ${col.label}`}>
                            {col.label}
                            <span className="sort-dir">
                              {sortKey === col.sort ? (order === "asc" ? "↑" : "↓") : ""}
                            </span>
                          </button>
                        ) : <span>{col.label}</span>}
                        {col.metric && (
                          <button className={`th-filter ${on ? "on" : ""}`}
                            aria-label={`Filter ${col.label}`}
                            title={`Filter ${col.label}`}
                            onClick={() => setOpenFilter(openFilter === key ? null : key)}>
                            ▾
                          </button>
                        )}
                      </div>
                      {col.metric && openFilter === key && (
                        <div className="col-filter" onClick={(e) => e.stopPropagation()}>
                          <div className="col-filter-row">
                            <span>Min</span>
                            <input type="number" step="0.1" autoFocus
                              placeholder="no minimum"
                              value={band?.min ?? ""}
                              onChange={(e) => setBound(key, "min", e.target.value)} />
                          </div>
                          <div className="col-filter-row">
                            <span>Max</span>
                            <input type="number" step="0.1"
                              placeholder="no maximum"
                              value={band?.max ?? ""}
                              onChange={(e) => setBound(key, "max", e.target.value)} />
                          </div>
                          <div className="col-filter-actions">
                            <button className="btn tiny"
                              onClick={() => setFilters((prev) => {
                                const next = { ...prev };
                                delete next[key];
                                return next;
                              })}>Clear</button>
                            <button className="btn tiny primary"
                              onClick={() => setOpenFilter(null)}>Done</button>
                          </div>
                        </div>
                      )}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody>
              {filtered.map((r) => (
                <tr key={r.strategy_id} className={`clickable ${selectedId === r.strategy_id ? "selected" : ""}`}
                  onClick={() => { setSelectedId(r.strategy_id); }}>
                  <td onClick={(e) => e.stopPropagation()}>
                    <input type="checkbox" checked={checks.includes(r.strategy_id)}
                      aria-label={`select ${r.strategy_id} for stress tests`}
                      onChange={() => setChecks((cur) => cur.includes(r.strategy_id)
                        ? cur.filter((x) => x !== r.strategy_id)
                        : [...cur, r.strategy_id])} />
                  </td>
                  {visibleCols.map((col) => (
                    <td key={col.key} className={col.num ? "num" : undefined}>
                      {gridCell(r, col)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        )}
        {!loading && filtered.length === 0 && (
          <Empty title="No strategies in this run yet">
            {live ? "The search is still running." : "Nothing cleared the gates in this run."}
          </Empty>
        )}
      </Section>

      {selectedId && detail && (
        <div className="detail">
          <div className="detail-head">
            <div>
              <div className="eyebrow">{detail.symbol} · {detail.timeframe} · {detail.direction}</div>
              <h2 className="mono">{detail.strategy_id}</h2>
            </div>
            <div className="head-actions">
              <Badge tone="accent">score {fmt(detail.score, 3)}</Badge>
              <button className="btn small" disabled={archiving}
                title="Save this strategy permanently in the Hall of Fame bank"
                onClick={() => savePermanent(detail.strategy_id)}>
                {archiving ? "Saving…" : "Save permanent record"}
              </button>
              {onProof && (
                <button className="btn small" title="Send only this strategy to the stress pipeline"
                  onClick={() => onProof(detail.strategy_id)}>Stress</button>
              )}
              <button className="btn small" onClick={() => exportEa(detail.strategy_id)}>
                <Icon name="download" size={14} />MQ5
              </button>
              <button className="btn small" onClick={() => exportJson(detail.strategy_id)}>
                <Icon name="download" size={14} />JSON
              </button>
              <button className="btn small icon" title="Close detail"
                aria-label="Close detail" onClick={() => setSelectedId(undefined)}>
                <Icon name="close" size={14} />
              </button>
            </div>
          </div>

          {archiveMsg && <div className="callout" style={{ marginBottom: 12 }}>{archiveMsg}</div>}

          <div className="detail-grid">
            <Section title="Rules">
              <div className="rules">
                {detail.rules.long.length > 0 && (
                  <div><span className="rule-side long">Long</span>
                    <ul>{detail.rules.long.map((r) => <li key={r}>{r}</li>)}</ul></div>
                )}
                {detail.rules.short.length > 0 && (
                  <div><span className="rule-side short">Short</span>
                    <ul>{detail.rules.short.map((r) => <li key={r}>{r}</li>)}</ul></div>
                )}
                {detail.rules.exits.length > 0 && (
                  <div><span className="rule-side exit">Exit</span>
                    <ul>{detail.rules.exits.map((r) => <li key={r}>{r}</li>)}</ul></div>
                )}
                <div><span className="rule-side long">Long exit</span>
                  <ul>
                    {detail.rules.exits_long.map((r) => <li key={r}>{r}</li>)}
                    {detail.rules.exits_long.length === 0 && <li className="muted">No indicator exit</li>}
                  </ul>
                </div>
                <div><span className="rule-side short">Short exit</span>
                  <ul>
                    {detail.rules.exits_short.map((r) => <li key={r}>{r}</li>)}
                    {detail.rules.exits_short.length === 0 && <li className="muted">No indicator exit</li>}
                  </ul>
                </div>
              </div>
              <div className="exit-summary">
                <div><span>{detail.rules.stop_loss}</span></div>
                <div><span>{detail.rules.take_profit}</span></div>
                <div><span>{detail.rules.trailing}</span></div>
                <div><span>Opposite signal: {detail.rules.opposite_signal}</span></div>
                <div><span>Entry orders: {detail.rules.orders}</span></div>
                <div><span>Max bars: {detail.rules.max_bars}</span></div>
              </div>
            </Section>
            <Section title="Metrics" subtitle="IS was used for selection. OOS was not.">
              <MetricsTable isMetrics={detail.metrics_is} oos={detail.metrics_oos} />
            </Section>
          </div>

          <Section title="Equity" subtitle="Daily mark-to-market with the IS and OOS segments.">
            <LineChart data={equity} splitTs={splitTs} height={320} />
          </Section>

          <Section title="Trades" subtitle={`${trades.length} shown`}>
            <div className="trades-wrap">
              <table className="table">
                <thead>
                  <tr><th>#</th><th>Entry</th><th>Exit</th><th>Side</th><th className="num">Entry</th>
                    <th className="num">Exit</th><th className="num">P/L</th><th>Reason</th></tr>
                </thead>
                <tbody>
                  {trades.map((t, i) => (
                    <tr key={i}>
                      <td className="mono">{i + 1}</td>
                      <td className="mono">{String(t.entry_ts).slice(0, 16)}</td>
                      <td className="mono">{String(t.exit_ts).slice(0, 16)}</td>
                      <td><span className={`side ${t.side}`}>{t.side}</span></td>
                      <td className="num">{t.entry}</td>
                      <td className="num">{t.exit}</td>
                      <td className={`num ${t.pnl >= 0 ? "pos" : "neg"}`}>{fmt(t.pnl)}</td>
                      <td>{REASONS[t.reason] || t.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Section>
        </div>
      )}
    </div>
  );
}
