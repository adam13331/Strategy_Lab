import React, { useEffect, useMemo, useState } from "react";
import { api, fmt, pct } from "../api";
import {
  Badge, Empty, ErrorBox, Icon, LineChart, Loading, PageHeader, Section, SplitRail,
} from "../components";
import type { Metrics, RunInfo, StrategyDetail, StrategyRow } from "../types";

const FUNNEL: { key: string; label: string; tone: string }[] = [
  { key: "generated", label: "Tested", tone: "neutral" },
  { key: "structural_duplicate", label: "Structural duplicate", tone: "warn" },
  { key: "error", label: "Errors", tone: "bad" },
  { key: "is_fail", label: "Failed in-sample", tone: "bad" },
  { key: "ratio_fail", label: "Decay ratio", tone: "warn" },
  { key: "quick_fail", label: "Cross-checks", tone: "warn" },
  { key: "oos_fail", label: "Failed OOS (enforced)", tone: "warn" },
  { key: "accepted", label: "Accepted", tone: "good" },
];

const REASONS: Record<number, string> = {
  1: "Stop loss", 2: "Take profit", 3: "Trailing", 4: "Exit signal",
  5: "Opposite signal", 6: "Session end", 7: "Max bars", 8: "OOS split", 9: "Data end",
};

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
  const rows: { l: string; k: keyof Metrics; f?: (n: number) => string }[] = [
    { l: "Trades", k: "trades", f: (n) => fmt(n, 0) },
    { l: "Net return", k: "net_return", f: (n) => pct(n) },
    { l: "Max drawdown", k: "max_dd", f: (n) => pct(n) },
    { l: "Return / max DD", k: "return_dd" },
    { l: "Sharpe", k: "sharpe" },
    { l: "Stagnation (days)", k: "stagnation_days", f: (n) => fmt(n, 0) },
    { l: "Profit factor", k: "profit_factor" },
    { l: "Win rate", k: "win_rate", f: (n) => pct(n, 1) },
    { l: "Avg trade", k: "avg_trade" },
  ];
  return (
    <table className="table metrics-table">
      <thead>
        <tr>
          <th>Metric</th><th className="num">IS</th>
          <th className="num">OOS</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => {
          const f = r.f ?? ((n: number) => fmt(n));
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
  );
}

export function RunsPage({ runs, runId, setRunId, selectedId, setSelectedId, refreshRuns, openStrategy, goGenerate, onProof }: {
  runs: RunInfo[]; runId?: string; setRunId: (id: string) => void;
  selectedId?: string; setSelectedId: (id?: string) => void;
  refreshRuns: () => Promise<void>; openStrategy: (id: string) => void;
  goGenerate: () => void;
  onProof?: (id: string, tab: "stress" | "walkforward") => void;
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
  const limit = 50;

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

  useEffect(() => {
    if (!runId) { setRows([]); setTotal(0); return; }
    let alive = true;
    setLoading(true); setError(null);
    api.get<any>(`/api/strategies?run_id=${runId}&limit=${limit}&offset=${offset}`)
      .then((r) => { if (alive) { setRows(r.items); setTotal(r.total); } })
      .catch((e) => { if (alive) setError(String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [runId, offset]);

  useEffect(() => {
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

  async function stop() {
    if (!runId) return;
    try { await api.post(`/api/runs/${runId}/stop`); }
    catch (e) { setError(String(e)); }
  }

  async function exportEa(id: string) {
    setError(null);
    try {
      const r = await fetch(`/api/strategies/${id}/export-ea`);
      if (!r.ok) throw new Error(await r.text());
      download(await r.blob(), `${id}.mq5`);
    } catch (e) { setError(String(e)); }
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

  const accepted = run?.accepted ?? run?.stats?.accepted ?? 0;
  const target = run?.target ?? run?.stats?.target ?? run?.config?.target_accepted ?? 0;
  const attempts = run?.attempts ?? run?.stats?.attempts ?? 0;
  const funnel = run?.funnel ?? run?.stats?.funnel ?? {};
  const progress = target ? Math.min(100, (accepted / target) * 100) : 0;
  const live = ["queued", "running", "stopping"].includes(status);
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
            <select value={runId ?? ""} onChange={(e) => setRunId(e.target.value)}>
              {runs.map((r) => (
                <option key={r.run_id} value={r.run_id}>
                  {r.run_id} · {r.status} · {r.name || ""}
                </option>
              ))}
            </select>
            {live && <button className="btn danger" onClick={stop}>Stop run</button>}
          </>
        } />
      <ErrorBox error={error} />

      {run && (
        <>
          <div className="run-hero">
            <div className="run-progress">
              <div className="run-progress-head">
                <Badge tone={statusTone(status) as any}>{status}</Badge>
                <span className="mono">{fmt(accepted, 0)} / {fmt(target, 0)} accepted</span>
              </div>
              <div className="progress"><div style={{ width: `${progress}%` }} /></div>
              <div className="run-sub">
                <span>{fmt(attempts, 0)} tested</span>
                <span>{fmt(run.throughput ?? 0, 2)}/s</span>
                <span>{fmt(run.elapsed ?? 0, 0)} s</span>
                <span>{cfg?.timeframe} · {cfg?.symbols?.join(", ")}</span>
              </div>
              <SplitRail is={100 - oosShare} oos={oosShare} />
            </div>
            <div className="run-funnel">
              {FUNNEL.map((f) => {
                const v = Number((funnel as any)[f.key] || 0);
                const base = Number((funnel as any).generated || attempts || 0);
                const w = base ? Math.max(v > 0 ? 2 : 0, (v / base) * 100) : 0;
                return (
                  <div className="funnel-row" key={f.key}>
                    <span>{f.label}</span>
                    <div className="funnel-track">
                      <div className={`funnel-fill ${f.tone}`} style={{ width: `${w}%` }} />
                    </div>
                    <b>{fmt(v, 0)}</b>
                  </div>
                );
              })}
            </div>
          </div>
          {run.error && <ErrorBox error={run.error} />}
        </>
      )}

      <Section title="Accepted strategies" subtitle={`${total} kept from run ${runId ?? "—"}`}
        right={
          <div className="toolbar-right">
            <input className="search" placeholder="Filter by id, symbol or side" value={query}
              onChange={(e) => setQuery(e.target.value)} />
            <button className="btn tiny" disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - limit))}>Prev</button>
            <span className="mono small muted">{offset + 1}–{Math.min(offset + limit, total)}</span>
            <button className="btn tiny" disabled={offset + limit >= total}
              onClick={() => setOffset(offset + limit)}>Next</button>
          </div>
        }>
        {loading && rows.length === 0 ? <Loading what="Loading strategies" /> : (
          <table className="table strategy-table">
            <thead>
              <tr>
                <th>Strategy</th><th>Market</th><th>Side</th>
                <th className="num">IS Sharpe</th><th className="num">IS R/DD</th><th className="num">IS trades</th>
                <th className="num">OOS Sharpe</th><th className="num">OOS R/DD</th><th className="num">OOS trades</th>
                <th className="num">Corr</th><th className="num">Score</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((r) => (
                <tr key={r.strategy_id} className={`clickable ${selectedId === r.strategy_id ? "selected" : ""}`}
                  onClick={() => { setSelectedId(r.strategy_id); }}>
                  <td className="mono">{r.strategy_id}</td>
                  <td>{r.symbol} <span className="muted">{r.timeframe}</span></td>
                  <td>{r.direction}</td>
                  <td className="num">{fmt(r.metrics_is.sharpe)}</td>
                  <td className="num">{fmt(r.metrics_is.return_dd)}</td>
                  <td className="num">{fmt(r.metrics_is.trades, 0)}</td>
                  <td className="num">{fmt(r.metrics_oos.sharpe)}</td>
                  <td className="num">{fmt(r.metrics_oos.return_dd)}</td>
                  <td className="num">{fmt(r.metrics_oos.trades, 0)}</td>
                  <td className="num">{r.correlation_max == null ? "—" : fmt(r.correlation_max, 3)}</td>
                  <td className="num">{fmt(r.score, 3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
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
              {onProof && (
                <>
                  <button className="btn small" title="Send only this strategy to the stress pipeline"
                    onClick={() => onProof(detail.strategy_id, "stress")}>Stress</button>
                  <button className="btn small" title="Walk-forward on only this strategy"
                    onClick={() => onProof(detail.strategy_id, "walkforward")}>Validate</button>
                </>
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
                <div><span className="rule-side exit">Exit</span>
                  <ul>
                    {detail.rules.exits.map((r) => <li key={r}>{r}</li>)}
                    {detail.rules.exits.length === 0 && <li className="muted">No indicator exit</li>}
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
