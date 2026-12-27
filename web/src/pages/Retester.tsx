import React from "react";
import { api, fmt, pct } from "../api";
import { Badge, Empty, ErrorBox, Field, LineChart, Num, PageHeader, Section, Stat } from "../components";

/* Retester: pick one stored strategy, edit its symbol/timeframe/parameters and
   sizing, re-run it, then shuffle its trades to estimate the max drawdown at
   the 95th percentile.  That drawdown is used to size the strategy.  The final
   setup is saved under a new name in the Retester bank so the MT5 Backtester
   and EA export can use it. */

const TIMEFRAMES = ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"];

type SearchRow = {
  strategy_id: string; source: string; bank_id?: string | null;
  bank_name?: string | null; run_id?: string | null;
  symbol: string; timeframe: string; direction?: string;
  metrics_oos?: any; score?: number | null;
};

type ParamRow = {
  key: string; indicator: string; indicator_label: string;
  name: string; label: string; value: number;
  min: number; max: number; step: number; integer: boolean;
};

type Sizing = {
  mode: string; fixed_lot: number; risk_percent: number;
  lot_per_10k: number; fixed_risk_money: number;
  balance: number; leverage: number; spread_pips: number;
  slippage_pips: number; commission_per_lot: number;
};

type Inspect = {
  strategy_id: string; bank_id?: string | null; source_run_id?: string | null;
  symbol: string; timeframe: string; direction?: string;
  sizing: Sizing; modes: string[]; parameters: ParamRow[]; rules?: any;
};

type Shuffle = {
  rounds: number; trades: number; valid: boolean;
  mean: number; median: number; p05: number; p95: number; p99: number; max: number;
};

type Suggested = {
  sizing_mode: string; sizing: Sizing; fixed_lot: number; risk_percent: number;
  lot_per_10k: number; fixed_risk_money: number;
  factor: number; metrics_is: any; metrics_oos: any; metrics_all: any;
  shuffle: Shuffle;
};

type RunResult = {
  strategy_id: string; symbol: string; timeframe: string;
  sizing: Sizing; modes: string[];
  metrics_is: any; metrics_oos: any; metrics_all: any;
  equity: { ts: string; equity: number; segment?: string }[];
  trades: number; shuffle: Shuffle; target_dd_pct: number;
  suggested: Suggested | null; note?: string | null;
};

type Saved = {
  strategy_id: string; bank_id: string; symbol: string; timeframe: string;
  sizing: Sizing; message: string;
  metrics_is: any; metrics_oos: any; metrics_all: any;
};

const modeLabel = (m: string) =>
  m === "risk_percent" ? "Risk %"
    : m === "lot_per_10k" ? "Lots per 10k balance"
      : m === "fixed_risk" ? "Fixed $ risk" : "Fixed lot";

const RISK_MODES = ["risk_percent", "fixed_risk"];

function MetricTable({ rows }: { rows: { name: string; m: any }[] }) {
  return (
    <div className="table-wrap">
      <table className="table">
        <thead>
          <tr>
            <th>Segment</th><th className="num">Trades</th><th className="num">Net</th>
            <th className="num">Max DD</th><th className="num">Return/DD</th>
            <th className="num">Sharpe</th><th className="num">PF</th><th className="num">Win %</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.name}>
              <td>{r.name}</td>
              <td className="num">{r.m?.trades ?? "—"}</td>
              <td className="num">{pct(r.m?.net_return)}</td>
              <td className="num">{pct(r.m?.max_dd)}</td>
              <td className="num">{fmt(r.m?.return_dd)}</td>
              <td className="num">{fmt(r.m?.sharpe)}</td>
              <td className="num">{fmt(r.m?.profit_factor)}</td>
              <td className="num">{pct(r.m?.win_rate)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function SizingText({ mode, fixedLot, riskPercent, lotPer10k, fixedRiskMoney }: {
  mode: string; fixedLot: number; riskPercent: number;
  lotPer10k: number; fixedRiskMoney: number;
}) {
  if (mode === "risk_percent") return <>{riskPercent}% risk per trade</>;
  if (mode === "lot_per_10k") return <>{lotPer10k} lots per 10k balance</>;
  if (mode === "fixed_risk") return <>${fixedRiskMoney} risk per trade</>;
  return <>{fixedLot} lots</>;
}

export function RetesterPage() {
  const [query, setQuery] = React.useState("");
  const [rows, setRows] = React.useState<SearchRow[]>([]);
  const [searching, setSearching] = React.useState(false);
  const [selected, setSelected] = React.useState<SearchRow | null>(null);
  const [detail, setDetail] = React.useState<Inspect | null>(null);
  const [loading, setLoading] = React.useState(false);
  const [symbols, setSymbols] = React.useState<string[]>([]);

  const [symbol, setSymbol] = React.useState("");
  const [timeframe, setTimeframe] = React.useState("H1");
  const [paramValues, setParamValues] = React.useState<Record<string, number>>({});
  const [sizingMode, setSizingMode] = React.useState("fixed_lot");
  const [fixedLot, setFixedLot] = React.useState(0.1);
  const [riskPercent, setRiskPercent] = React.useState(1);
  const [lotPer10k, setLotPer10k] = React.useState(0.1);
  const [fixedRiskMoney, setFixedRiskMoney] = React.useState(100);
  const [balance, setBalance] = React.useState(10000);
  const [leverage, setLeverage] = React.useState(30);
  const [spread, setSpread] = React.useState(0);
  const [slippage, setSlippage] = React.useState(0);
  const [commission, setCommission] = React.useState(0);
  const [rounds, setRounds] = React.useState(2000);
  const [targetDd, setTargetDd] = React.useState(20);

  const [result, setResult] = React.useState<RunResult | null>(null);
  const [running, setRunning] = React.useState(false);
  const [name, setName] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const [saved, setSaved] = React.useState<Saved | null>(null);
  const [archiving, setArchiving] = React.useState(false);
  const [archiveMsg, setArchiveMsg] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  async function search(q = query) {
    setSearching(true); setError(null);
    try {
      const r = await api.get<{ items: SearchRow[] }>(
        `/api/retester/search?q=${encodeURIComponent(q)}&limit=60`);
      setRows(r.items || []);
    } catch (e) { setError(String(e)); }
    finally { setSearching(false); }
  }

  React.useEffect(() => {
    api.get<{ symbol: string }[]>("/api/symbols")
      .then((list) => setSymbols((list || []).map((s) => s.symbol).filter(Boolean)))
      .catch(() => {});
  }, []);

  // Search as the user types; partial strategy names match on the server.
  React.useEffect(() => {
    setSearching(true);
    const timer = setTimeout(() => { search(query); }, 250);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);

  async function pick(row: SearchRow) {
    setLoading(true); setError(null); setSelected(row);
    setResult(null); setSaved(null); setArchiveMsg(null);
    try {
      const q = row.bank_id ? `?bank_id=${encodeURIComponent(row.bank_id)}` : "";
      const d = await api.get<Inspect>(
        `/api/retester/strategy/${encodeURIComponent(row.strategy_id)}${q}`);
      setDetail(d);
      setSymbol(d.symbol || row.symbol || "");
      setTimeframe((d.timeframe || row.timeframe || "H1").toUpperCase());
      const pv: Record<string, number> = {};
      for (const p of d.parameters || []) pv[p.key] = p.value;
      setParamValues(pv);
      const wanted = d.modes?.length ? d.modes : ["fixed_lot"];
      setSizingMode(wanted.includes(d.sizing.mode) ? d.sizing.mode : wanted[0]);
      setFixedLot(d.sizing.fixed_lot);
      setRiskPercent(d.sizing.risk_percent);
      setLotPer10k(d.sizing.lot_per_10k ?? 0.1);
      setFixedRiskMoney(d.sizing.fixed_risk_money ?? 100);
      setBalance(d.sizing.balance);
      setLeverage(d.sizing.leverage);
      setSpread(d.sizing.spread_pips);
      setSlippage(d.sizing.slippage_pips);
      setCommission(d.sizing.commission_per_lot);
      setRounds(2000);
      setTargetDd(20);
      setName(`${d.strategy_id}_sized`);
    } catch (e) { setError(String(e)); setDetail(null); }
    finally { setLoading(false); }
  }

  function payload() {
    if (!detail || !selected) return null;
    return {
      strategy_id: detail.strategy_id,
      bank_id: selected.bank_id || "",
      symbol, timeframe, params: paramValues,
      sizing: sizingMode, fixed_lot: fixedLot, risk_percent: riskPercent,
      lot_per_10k: lotPer10k, fixed_risk_money: fixedRiskMoney,
      balance, leverage, spread_pips: spread, slippage_pips: slippage,
      commission_per_lot: commission,
    };
  }

  async function run() {
    const body = payload();
    if (!body) return;
    setRunning(true); setError(null); setSaved(null);
    try {
      const r = await api.post<RunResult, Record<string, unknown>>("/api/retester/run", {
        ...body, shuffle_rounds: rounds, target_dd_pct: targetDd,
      });
      setResult(r);
    } catch (e) { setError(String(e)); }
    finally { setRunning(false); }
  }

  function applySuggested() {
    const s = result?.suggested;
    if (!s) return;
    if (s.sizing_mode === "risk_percent") {
      setSizingMode("risk_percent");
      setRiskPercent(s.sizing.risk_percent);
    } else if (s.sizing_mode === "fixed_risk") {
      setSizingMode("fixed_risk");
      setFixedRiskMoney(s.sizing.fixed_risk_money);
    } else if (s.sizing_mode === "lot_per_10k") {
      setSizingMode("lot_per_10k");
      setLotPer10k(s.sizing.lot_per_10k);
    } else {
      setSizingMode("fixed_lot");
      setFixedLot(s.sizing.fixed_lot);
    }
  }

  async function save() {
    const body = payload();
    if (!body) return;
    if (!name.trim()) { setError("Enter a name for the new strategy"); return; }
    setSaving(true); setError(null); setArchiveMsg(null);
    try {
      const r = await api.post<Saved, Record<string, unknown>>("/api/retester/save", {
        ...body, name: name.trim(),
      });
      setSaved(r);
      search(query);
    } catch (e) { setError(String(e)); }
    finally { setSaving(false); }
  }

  async function savePermanent() {
    if (!saved) return;
    setArchiving(true); setError(null); setArchiveMsg(null);
    try {
      const r = await api.post<any>(
        `/api/strategies/${encodeURIComponent(saved.strategy_id)}/archive`,
        { bank_id: saved.bank_id || null });
      setArchiveMsg(`Saved ${r.archive_id} permanently in the Hall of Fame bank ${r.bank_id}.`);
    } catch (e) { setError(String(e)); }
    finally { setArchiving(false); }
  }

  const modes = detail?.modes?.length ? detail.modes : ["fixed_lot"];
  const splitTs = result?.equity?.find((p) => p.segment === "OOS")?.ts;

  return (
    <div className="page">
      <PageHeader title="Retester"
        description="Find a strategy, edit its symbol, timeframe or parameters, set position sizing, and read the trade-shuffle 95% max drawdown. Save the result under a new name for the MT5 Backtester." />

      <Section title="1 · Find a strategy"
        subtitle="Results update as you type. A part of the strategy name is enough. Empty search lists recent strategies.">
        <div className="row-actions">
          <input value={query} placeholder="Part of a strategy name, e.g. rsi or manual_"
            onChange={(e) => setQuery(e.target.value)}
            style={{ minWidth: 320 }} />
          {searching && <span className="muted small">Searching…</span>}
        </div>
        {!rows.length && !searching && (
          <Empty title="No strategies found">Try another name or clear the search.</Empty>
        )}
        {rows.length > 0 && (
          <div className="table-wrap" style={{ maxHeight: 320, overflow: "auto", marginTop: 12 }}>
            <table className="table">
              <thead>
                <tr>
                  <th>Strategy</th><th>Source</th><th>Symbol</th><th>Timeframe</th>
                  <th className="num">OOS Net</th><th className="num">OOS DD</th>
                  <th className="num">Score</th><th />
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const on = selected?.strategy_id === r.strategy_id
                    && (selected?.bank_id || "") === (r.bank_id || "");
                  return (
                    <tr key={`${r.source}:${r.bank_id || ""}:${r.strategy_id}`}
                      onClick={() => pick(r)} style={{ cursor: "pointer" }}>
                      <td className="mono">{r.strategy_id}</td>
                      <td>
                        {r.bank_id
                          ? <Badge tone="accent">{r.bank_name || r.bank_id}</Badge>
                          : <Badge tone="neutral">{r.run_id === "retester" ? "Retester" : "Run"}</Badge>}
                      </td>
                      <td>{r.symbol}</td>
                      <td>{r.timeframe}</td>
                      <td className="num">{pct(r.metrics_oos?.net_return)}</td>
                      <td className="num">{fmt(r.metrics_oos?.max_dd, 2)}%</td>
                      <td className="num">{fmt(r.score)}</td>
                      <td>
                        <button className={`btn small ${on ? "primary" : ""}`}
                          onClick={(e) => { e.stopPropagation(); pick(r); }}>
                          {on ? "Selected" : "Select"}
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <ErrorBox error={error} />
        {loading && <div className="muted" style={{ marginTop: 8 }}>Loading strategy…</div>}
      </Section>

      {detail && (
        <Section title={`2 · Edit ${detail.strategy_id}`}
          subtitle="Changes here apply to the copy you save. The original strategy is not changed.">
          <div className="form-grid">
            <Field label="Symbol" hint="Lab data symbol used for the backtest.">
              <select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
                {symbol && !symbols.includes(symbol) && <option value={symbol}>{symbol}</option>}
                {symbols.map((s) => <option key={s} value={s}>{s}</option>)}
              </select>
            </Field>
            <Field label="Timeframe">
              <select value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
                {TIMEFRAMES.map((tf) => <option key={tf} value={tf}>{tf}</option>)}
              </select>
            </Field>
          </div>

          {(detail.parameters || []).length > 0 && (
            <>
              <div className="muted" style={{ margin: "14px 0 6px" }}>Strategy parameters</div>
              <div className="form-grid">
                {detail.parameters.map((p) => (
                  <Field key={p.key} label={`${p.indicator_label} · ${p.label}`}
                    hint={`${p.min} – ${p.max}`}>
                    <Num value={paramValues[p.key] ?? p.value}
                      step={p.step || 1} min={p.min} max={p.max}
                      onChange={(v) => setParamValues((cur) => ({ ...cur, [p.key]: v }))} />
                  </Field>
                ))}
              </div>
            </>
          )}

          <div className="muted" style={{ margin: "16px 0 6px" }}>Position sizing</div>
          <div className="form-grid">
            <Field label="Sizing method"
              hint={!modes.some((m) => RISK_MODES.includes(m))
                ? "Risk % and fixed $ risk need a stop loss; this strategy has none."
                : "Fixed lot keeps one volume. Other methods size each entry from balance or stop distance."}>
              <select value={sizingMode} onChange={(e) => setSizingMode(e.target.value)}>
                {modes.map((m) => <option key={m} value={m}>{modeLabel(m)}</option>)}
              </select>
            </Field>
            {sizingMode === "risk_percent" && (
              <Field label="Risk per trade" hint="Percent of current balance risked at the stop.">
                <Num value={riskPercent} step={0.1} min={0.01} max={100}
                  onChange={setRiskPercent} suffix="%" />
              </Field>
            )}
            {sizingMode === "fixed_risk" && (
              <Field label="Fixed risk per trade" hint="Money risked at the stop on every trade. Does not grow with balance.">
                <Num value={fixedRiskMoney} step={10} min={0.01} max={1000000000}
                  onChange={setFixedRiskMoney} suffix="USD" />
              </Field>
            )}
            {sizingMode === "lot_per_10k" && (
              <Field label="Lots per 10k balance" hint="Lots = value × current balance / 10,000. Works without a stop loss.">
                <Num value={lotPer10k} step={0.01} min={0.0001} max={10000}
                  onChange={setLotPer10k} suffix="lots" />
              </Field>
            )}
            {sizingMode === "fixed_lot" && (
              <Field label="Fixed lot" hint="Lots traded on every entry.">
                <Num value={fixedLot} step={0.01} min={0.01} max={10000}
                  onChange={setFixedLot} suffix="lots" />
              </Field>
            )}
            <Field label="Balance"><Num value={balance} step={1000} min={100}
              onChange={setBalance} suffix="USD" /></Field>
            <Field label="Leverage"><Num value={leverage} step={1} min={1}
              onChange={setLeverage} suffix=":1" /></Field>
            <Field label="Spread"><Num value={spread} step={0.1} min={0}
              onChange={setSpread} suffix="pips" /></Field>
            <Field label="Slippage"><Num value={slippage} step={0.1} min={0}
              onChange={setSlippage} suffix="pips" /></Field>
            <Field label="Commission / lot"><Num value={commission} step={1} min={0}
              onChange={setCommission} suffix="USD" /></Field>
          </div>

          <div className="muted" style={{ margin: "16px 0 6px" }}>Trade shuffle sizing</div>
          <div className="form-grid">
            <Field label="Shuffle rounds" hint="Random trade orders used for the drawdown estimate.">
              <Num value={rounds} step={100} min={50} max={20000} onChange={setRounds} />
            </Field>
            <Field label="Target max drawdown (p95)"
              hint="Sizing is scaled so the shuffled p95 max drawdown matches this. 0 = no suggestion.">
              <Num value={targetDd} step={1} min={0} max={100} onChange={setTargetDd} suffix="%" />
            </Field>
          </div>

          <div className="row-actions" style={{ marginTop: 14 }}>
            <button className="btn primary" disabled={running} onClick={run}>
              {running ? "Backtesting & shuffling…" : "Run retest"}
            </button>
          </div>
          <ErrorBox error={error} />
        </Section>
      )}

      {result && (
        <Section title="3 · Retest result"
          subtitle={`${result.symbol} ${result.timeframe} · ${modeLabel(result.sizing.mode)} · ${result.trades} closed trades`}>
          <MetricTable rows={[
            { name: "In-sample", m: result.metrics_is },
            { name: "Out-of-sample", m: result.metrics_oos },
            { name: "All trades", m: result.metrics_all },
          ]} />
          <div className="stat-grid" style={{ marginTop: 12 }}>
            <Stat label="Shuffle median max DD" value={`${fmt(result.shuffle.median, 2)}%`} />
            <Stat label="Shuffle p95 max DD" value={`${fmt(result.shuffle.p95, 2)}%`}
              sub={`${result.shuffle.rounds} rounds`} />
            <Stat label="Shuffle p99 max DD" value={`${fmt(result.shuffle.p99, 2)}%`} />
            <Stat label="Shuffle worst max DD" value={`${fmt(result.shuffle.max, 2)}%`} />
          </div>
          {result.equity?.length > 0 && (
            <div style={{ marginTop: 12 }}>
              <LineChart data={result.equity} splitTs={splitTs} height={220} />
            </div>
          )}
          {result.note && <div className="callout" style={{ marginTop: 12 }}>{result.note}</div>}
          {result.suggested && (
            <div className="callout" style={{ marginTop: 12 }}>
              <div>
                <strong>Suggested sizing for {fmt(result.target_dd_pct, 1)}% p95 max drawdown:</strong>{" "}
                <SizingText mode={result.suggested.sizing_mode}
                  fixedLot={result.suggested.fixed_lot}
                  riskPercent={result.suggested.risk_percent}
                  lotPer10k={result.suggested.lot_per_10k}
                  fixedRiskMoney={result.suggested.fixed_risk_money} />
                {" "}<span className="muted">(scaled ×{fmt(result.suggested.factor, 2)})</span>
              </div>
              <div className="muted" style={{ marginTop: 4 }}>
                New shuffle p95 max DD {fmt(result.suggested.shuffle.p95, 2)}%,
                p99 {fmt(result.suggested.shuffle.p99, 2)}% ·
                all-trades net {pct(result.suggested.metrics_all?.net_return)},
                max DD {pct(result.suggested.metrics_all?.max_dd)}
              </div>
              <div className="row-actions" style={{ marginTop: 8 }}>
                <button className="btn small primary" onClick={applySuggested}>
                  Apply suggested sizing
                </button>
                <span className="muted">Then run again to confirm, or save directly.</span>
              </div>
            </div>
          )}
        </Section>
      )}

      {detail && (
        <Section title="4 · Save as a new strategy"
          subtitle="Stores a new strategy id in the Retester bank with its metrics, equity and trades. The MT5 Backtester and EA export can then pick it.">
          <div className="form-grid">
            <Field label="New strategy name" hint="Letters, numbers, dot, dash and underscore. Must be unique.">
              <input value={name} onChange={(e) => setName(e.target.value)}
                placeholder="e.g. my_eurusd_sized" />
            </Field>
          </div>
          <div className="row-actions" style={{ marginTop: 12 }}>
            <button className="btn primary" disabled={saving || !name.trim()} onClick={save}>
              {saving ? "Saving…" : "Save strategy"}
            </button>
          </div>
          <ErrorBox error={error} />
          {saved && (
            <div className="callout" style={{ marginTop: 12 }}>
              <div><Badge tone="good">Saved</Badge>{" "}
                <span className="mono">{saved.strategy_id}</span> · {saved.symbol} {saved.timeframe}{" "}
                · <SizingText mode={saved.sizing.mode} fixedLot={saved.sizing.fixed_lot}
                  riskPercent={saved.sizing.risk_percent}
                  lotPer10k={saved.sizing.lot_per_10k}
                  fixedRiskMoney={saved.sizing.fixed_risk_money} />
              </div>
              <div className="muted" style={{ marginTop: 4 }}>{saved.message}</div>
              <div className="row-actions" style={{ marginTop: 8 }}>
                <button className="btn small primary" disabled={archiving} onClick={savePermanent}>
                  {archiving ? "Saving…" : "Save permanent record"}
                </button>
                <span className="muted">Adds the strategy to the Hall of Fame bank and freezes its record.</span>
              </div>
              {archiveMsg && <div className="muted" style={{ marginTop: 6 }}>{archiveMsg}</div>}
            </div>
          )}
        </Section>
      )}
    </div>
  );
}
