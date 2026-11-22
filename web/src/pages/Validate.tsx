import React, { useEffect, useState } from "react";
import { api, fmt, pct } from "../api";
import {
  Badge, Empty, ErrorBox, Field, Loading, Num, PageHeader, Section, Seg, Tabs,
} from "../components";
import type { RunInfo } from "../types";
import { StressPanel } from "./Stress";

type Tab = "stress" | "walkforward" | "whatif" | "revalidate";

type StrategyRef = { strategy_id: string; symbol: string; timeframe: string; run_id?: string };

export function ValidatePage({ runs, goBanks, initialStrategyId, initialTab }: {
  runs: RunInfo[]; goBanks?: (bankId?: string) => void;
  initialStrategyId?: string;
  initialTab?: Tab;
}) {
  const [tab, setTab] = useState<Tab>(initialTab || "stress");
  const [strategies, setStrategies] = useState<StrategyRef[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<any>("/api/strategies?limit=200")
      .then((r) => setStrategies(r.items || []))
      .catch(() => {});
  }, [runs.length]);

  // Arriving from a run or the library with a strategy in hand: open the tab the
  // caller asked for, with that strategy selected.
  useEffect(() => {
    if (initialTab) setTab(initialTab);
  }, [initialTab]);

  return (
    <div className="page">
      <PageHeader title="Validate"
        description="Prove a banked or just-accepted strategy: stress stages, walk-forward, what-if variants and fresh revalidation." />
      <Tabs<Tab> value={tab} onChange={setTab} tabs={[
        { id: "stress", label: "Stress" },
        { id: "walkforward", label: "Walk-forward" },
        { id: "whatif", label: "What-if" },
        { id: "revalidate", label: "Revalidate" },
      ]} />
      <ErrorBox error={error} />
      {tab === "stress" && <StressPanel runs={runs} goBanks={goBanks}
        initialStrategyId={initialStrategyId} />}
      {tab === "walkforward" && <WalkForward strategies={strategies}
        initialId={initialStrategyId} onError={setError} />}
      {tab === "whatif" && <WhatIf strategies={strategies}
        initialId={initialStrategyId} onError={setError} />}
      {tab === "revalidate" && <Revalidate strategies={strategies}
        initialId={initialStrategyId} onError={setError} />}
    </div>
  );
}

function StrategyPicker({ value, onChange, strategies }: {
  value: string; onChange: (v: string) => void; strategies: StrategyRef[];
}) {
  return (
    <Field label="Strategy" hint={strategies.length ? "Accepted strategies from stored runs." : "Run a generation first."}>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Select a strategy…</option>
        {strategies.map((s) => (
          <option key={s.strategy_id} value={s.strategy_id}>
            {s.strategy_id} · {s.symbol} {s.timeframe}
          </option>
        ))}
      </select>
    </Field>
  );
}

function WalkForward({ strategies, initialId, onError }: {
  strategies: StrategyRef[]; initialId?: string;
  onError: (e: string | null) => void;
}) {
  const [id, setId] = useState(initialId || "");
  const [isDays, setIsDays] = useState(252);
  const [oosDays, setOosDays] = useState(63);
  const [candidates, setCandidates] = useState(8);
  const [metric, setMetric] = useState<"sharpe" | "return_dd" | "net_return">("sharpe");
  const [matrix, setMatrix] = useState(false);
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<any>(null);

  async function run() {
    if (!id) return;
    setBusy(true); onError(null); setReport(null);
    try {
      const r = await api.post<any>("/api/validation/walk-forward", {
        strategy_id: id,
        matrix,
        config: { is_days: isDays, oos_days: oosDays, candidates, metric },
      });
      setReport(r);
    } catch (e) { onError(String(e)); }
    setBusy(false);
  }

  return (
    <>
      <Section title="Walk-forward" subtitle="Re-selects parameters on each older window and scores only the untouched window after it. Windows stay inside the in-sample region.">
        <div className="form-grid">
          <StrategyPicker value={id} onChange={setId} strategies={strategies} />
          <Field label="In-sample window"><Num value={isDays} min={30} step={21} suffix="d" onChange={setIsDays} /></Field>
          <Field label="Out-of-sample window"><Num value={oosDays} min={10} step={7} suffix="d" onChange={setOosDays} /></Field>
          <Field label="Candidates per window"><Num value={candidates} min={1} max={50} onChange={setCandidates} /></Field>
          <Field label="Selection metric">
            <Seg value={metric} options={[
              { value: "sharpe", label: "Sharpe" },
              { value: "return_dd", label: "Return/DD" },
              { value: "net_return", label: "Net" },
            ]} onChange={setMetric} />
          </Field>
          <Field label="Run the length matrix" hint="Three IS lengths by three OOS lengths.">
            <Seg value={matrix ? "yes" : "no"} options={[{ value: "no", label: "Single" }, { value: "yes", label: "Matrix" }]}
              onChange={(v) => setMatrix(v === "yes")} />
          </Field>
          <div className="form-action">
            <button className="btn primary" onClick={run} disabled={busy || !id}>
              {busy ? "Running…" : "Run walk-forward"}
            </button>
          </div>
        </div>
      </Section>

      {busy && <Loading what="Re-selecting parameters per window" />}
      {report?.cells && (
        <Section title="Matrix" subtitle="Efficiency is OOS net return over IS net return, summed across windows.">
          <table className="table">
            <thead><tr><th>IS days</th><th>OOS days</th><th className="num">Windows</th>
              <th className="num">Efficiency</th><th className="num">Profitable</th><th className="num">Avg OOS Sharpe</th></tr></thead>
            <tbody>
              {report.cells.map((c: any) => (
                <tr key={`${c.is_days}-${c.oos_days}`}>
                  <td className="num">{c.is_days}</td>
                  <td className="num">{c.oos_days}</td>
                  <td className="num">{c.windows}</td>
                  <td className="num">{fmt(c.efficiency)}</td>
                  <td className="num">{pct(c.profitable_pct, 1)}</td>
                  <td className="num">{fmt(c.avg_oos_sharpe)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Section>
      )}
      {report?.summary && (
        <>
          <div className="stat-grid">
            <div className="stat"><span className="stat-label">Windows scored</span>
              <span className="stat-value">{report.summary.scored}<span className="muted"> / {report.summary.windows}</span></span></div>
            <div className="stat"><span className="stat-label">Profitable windows</span>
              <span className="stat-value">{pct(report.summary.profitable_pct, 1)}</span></div>
            <div className="stat"><span className="stat-label">Efficiency</span>
              <span className="stat-value">{fmt(report.summary.efficiency)}</span></div>
            <div className="stat"><span className="stat-label">OOS net, summed</span>
              <span className="stat-value">{pct(report.summary.oos_net_return)}</span></div>
          </div>
          <Section title="Windows" subtitle="Each row is one selection window and the period it was scored on.">
            <table className="table">
              <thead><tr><th>#</th><th>IS days</th><th>OOS days</th><th>Selected</th>
                <th className="num">IS net</th><th className="num">OOS net</th><th className="num">Efficiency</th>
                <th className="num">OOS Sharpe</th><th className="num">OOS trades</th></tr></thead>
              <tbody>
                {report.windows.map((w: any) => (
                  <tr key={w.index}>
                    <td className="num">{w.index}</td>
                    <td className="num">{w.is_start_day}–{w.is_end_day}</td>
                    <td className="num">{w.oos_start_day}–{w.oos_end_day}</td>
                    <td>{w.params ?? <Badge tone="warn">no candidates</Badge>}</td>
                    <td className="num">{w.is ? pct(w.is.net_return) : "—"}</td>
                    <td className="num">{w.oos ? pct(w.oos.net_return) : "—"}</td>
                    <td className="num">{fmt(w.efficiency)}</td>
                    <td className="num">{w.oos ? fmt(w.oos.sharpe) : "—"}</td>
                    <td className="num">{w.oos ? fmt(w.oos.trades, 0) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Section>
        </>
      )}
    </>
  );
}

function WhatIf({ strategies, initialId, onError }: {
  strategies: StrategyRef[]; initialId?: string;
  onError: (e: string | null) => void;
}) {
  const [id, setId] = useState(initialId || "");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<any>(null);

  async function run() {
    if (!id) return;
    setBusy(true); onError(null); setReport(null);
    try {
      setReport(await api.post<any>(`/api/strategies/${id}/whatif`));
    } catch (e) { onError(String(e)); }
    setBusy(false);
  }

  return (
    <>
      <Section title="What-if" subtitle="Reduce the trade list and see what the strategy depends on. Costs one backtest; every variant is a metric recompute.">
        <div className="form-grid">
          <StrategyPicker value={id} onChange={setId} strategies={strategies} />
          <div className="form-action">
            <button className="btn primary" onClick={run} disabled={busy || !id}>
              {busy ? "Running…" : "Run what-if"}
            </button>
          </div>
        </div>
      </Section>
      {busy && <Loading what="Recomputing variants" />}
      {report && (
        <>
          <div className="stat-grid">
            <div className="stat"><span className="stat-label">Trades</span>
              <span className="stat-value">{report.trades}</span></div>
            <div className="stat"><span className="stat-label">Net return</span>
              <span className="stat-value">{pct(report.baseline.NetProfitInPct)}</span></div>
            <div className="stat"><span className="stat-label">Max drawdown</span>
              <span className="stat-value">{pct(report.baseline.DrawdownPct)}</span></div>
            <div className="stat"><span className="stat-label">Profit factor</span>
              <span className="stat-value">{fmt(report.baseline.ProfitFactor)}</span></div>
          </div>
          <Section title="Variants" subtitle="Change against the unchanged strategy.">
            <table className="table">
              <thead><tr><th>Variant</th><th className="num">Trades</th><th className="num">Net</th>
                <th className="num">Δ Net</th><th className="num">DD</th><th className="num">Δ DD</th>
                <th className="num">PF</th><th className="num">Δ PF</th></tr></thead>
              <tbody>
                {report.variants.map((v: any) => (
                  <tr key={v.id}>
                    <td>{v.label}</td>
                    <td className="num">{v.trades}</td>
                    <td className="num">{pct(v.metrics.NetProfitInPct)}</td>
                    <td className={`num ${v.delta.NetProfitInPct >= 0 ? "pos" : "neg"}`}>
                      {v.delta.NetProfitInPct > 0 ? "+" : ""}{fmt(v.delta.NetProfitInPct)}
                    </td>
                    <td className="num">{pct(v.metrics.DrawdownPct)}</td>
                    <td className={`num ${v.delta.DrawdownPct <= 0 ? "pos" : "neg"}`}>
                      {v.delta.DrawdownPct > 0 ? "+" : ""}{fmt(v.delta.DrawdownPct)}
                    </td>
                    <td className="num">{fmt(v.metrics.ProfitFactor)}</td>
                    <td className={`num ${v.delta.ProfitFactor >= 0 ? "pos" : "neg"}`}>
                      {v.delta.ProfitFactor > 0 ? "+" : ""}{fmt(v.delta.ProfitFactor)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {Object.keys(report.unsupported || {}).length > 0 && (
              <p className="hint" style={{ marginTop: 10 }}>
                Not computed: {Object.entries(report.unsupported).map(([k, v]) => `${k} (${v})`).join("; ")}.
              </p>
            )}
          </Section>
          <div className="two-col">
            {(["by_hour", "by_weekday"] as const).map((key) => (
              <Section key={key} title={key === "by_hour" ? "P/L by entry hour" : "P/L by weekday"}>
                <table className="table">
                  <thead><tr><th>{key === "by_hour" ? "Hour (UTC)" : "Day"}</th>
                    <th className="num">Trades</th><th className="num">P/L</th><th className="num">Win rate</th></tr></thead>
                  <tbody>
                    {(report.buckets?.[key] || []).map((b: any) => (
                      <tr key={String(b.key)}>
                        <td className="num">{key === "by_weekday" ? ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][b.key] : b.key}</td>
                        <td className="num">{b.trades}</td>
                        <td className={`num ${b.pl >= 0 ? "pos" : "neg"}`}>{fmt(b.pl)}</td>
                        <td className="num">{pct(b.win_rate, 1)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Section>
            ))}
          </div>
        </>
      )}
    </>
  );
}

function Revalidate({ strategies, initialId, onError }: {
  strategies: StrategyRef[]; initialId?: string;
  onError: (e: string | null) => void;
}) {
  const [bankId, setBankId] = useState("");
  const [strategyId, setStrategyId] = useState(initialId || "");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [single, setSingle] = useState<any>(null);
  const [history, setHistory] = useState<any[]>([]);

  async function loadHistory() {
    try {
      setHistory(await api.get<any[]>("/api/validation/revalidations?limit=50"));
    } catch {}
  }
  useEffect(() => { loadHistory(); }, []);

  async function run() {
    if (!bankId) return;
    setBusy(true); onError(null); setResult(null);
    try {
      const r = await api.post<any>("/api/validation/revalidate", { bank_id: bankId });
      setResult(r);
      await loadHistory();
    } catch (e) { onError(String(e)); }
    setBusy(false);
  }

  async function runOne() {
    if (!strategyId) return;
    setBusy(true); onError(null); setSingle(null);
    try {
      const r = await api.post<any>("/api/validation/revalidate",
        { strategy_id: strategyId });
      setSingle(r);
      await loadHistory();
    } catch (e) { onError(String(e)); }
    setBusy(false);
  }

  return (
    <>
      <Section title="Revalidate one strategy"
        subtitle="Re-runs a single accepted or banked strategy on today's data with the current gates, ratios and cross-checks, then records the change.">
        <div className="form-grid">
          <StrategyPicker value={strategyId} onChange={setStrategyId} strategies={strategies} />
          <div className="form-action">
            <button className="btn primary" onClick={runOne} disabled={busy || !strategyId}>
              {busy ? "Revalidating…" : "Revalidate strategy"}
            </button>
          </div>
        </div>
      </Section>
      {single && (
        <Section title={`Result · ${single.strategy_id}`}>
          <div className="stat-grid three">
            <div className="stat"><span className="stat-label">Status</span>
              <span className="stat-value">{single.status}</span></div>
            <div className="stat"><span className="stat-label">Gate</span>
              <span className="stat-value">{single.gate_segment || "—"}</span></div>
            <div className="stat"><span className="stat-label">Reason</span>
              <span className="stat-value">{single.reason || "—"}</span></div>
          </div>
        </Section>
      )}
      <Section title="Revalidate a bank" subtitle="Re-runs every banked strategy on today's data with the current gates, ratios and cross-checks, then records the change.">
        <div className="form-grid">
          <Field label="Bank id" hint="Copy it from the Library page.">
            <input value={bankId} onChange={(e) => setBankId(e.target.value)} placeholder="bank_…" />
          </Field>
          <div className="form-action">
            <button className="btn primary" onClick={run} disabled={busy || !bankId}>
              {busy ? "Revalidating…" : "Revalidate bank"}
            </button>
          </div>
        </div>
      </Section>
      {busy && <Loading what="Re-running banked strategies" />}
      {result && (
        <>
          <div className="stat-grid three">
            <div className="stat"><span className="stat-label">Checked</span>
              <span className="stat-value">{result.total}</span></div>
            <div className="stat"><span className="stat-label">Passed</span>
              <span className="stat-value">{result.passed}</span></div>
            <div className="stat"><span className="stat-label">Pass rate</span>
              <span className="stat-value">{pct(result.pass_rate * 100, 1)}</span></div>
          </div>
          <Section title="Results">
            <table className="table">
              <thead><tr><th>Strategy</th><th>Status</th><th>Gate</th><th>Reason</th>
                <th className="num">Δ Sharpe</th><th className="num">Δ net</th></tr></thead>
              <tbody>
                {result.results.map((r: any) => (
                  <tr key={r.strategy_id}>
                    <td className="mono">{r.strategy_id}</td>
                    <td><Badge tone={r.accepted ? "good" : "bad"}>{r.status}</Badge></td>
                    <td>{r.gate_segment || "—"}</td>
                    <td className="muted small">{r.reason || "cleared"}</td>
                    <td className="num">{fmt(r.delta?.sharpe)}</td>
                    <td className="num">{pct(r.delta?.net_return)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Section>
        </>
      )}
      <Section title="History" subtitle="Last 50 records.">
        {history.length === 0 ? <Empty title="No revalidations yet" /> : (
          <table className="table">
            <thead><tr><th>Checked</th><th>Bank</th><th>Strategy</th><th>Status</th><th className="num">Δ Sharpe</th></tr></thead>
            <tbody>
              {history.map((h, i) => (
                <tr key={`${h.revalidation_id}-${i}`}>
                  <td className="mono">{String(h.created_at || "").slice(0, 19)}</td>
                  <td className="mono">{h.bank_id || "—"}</td>
                  <td className="mono">{h.strategy_id || "—"}</td>
                  <td><Badge tone={h.accepted ? "good" : "bad"}>{h.status}</Badge></td>
                  <td className="num">{fmt(h.delta?.sharpe)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Section>
    </>
  );
}
