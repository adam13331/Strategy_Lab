import React, { useEffect, useState } from "react";
import { api, fmt, pct } from "../api";
import { Badge, ErrorBox, Field, Section } from "../components";
import type { SymbolInfo } from "../types";

const TIMEFRAMES = ["M5", "M15", "M30", "H1", "H4", "D1"];

/* Re-run every strategy of a bank on another market or a costlier execution
   profile. The result is stored as a new retest bank; the source is untouched. */
export function RetestPanel({ bankId, onDone }: {
  bankId: string; onDone?: () => void;
}) {
  const [symbols, setSymbols] = useState<string[]>([]);
  const [symbol, setSymbol] = useState("");
  const [timeframe, setTimeframe] = useState("");
  const [spread, setSpread] = useState(1);
  const [slippage, setSlippage] = useState(1);
  const [commission, setCommission] = useState(1);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<any | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<SymbolInfo[]>("/api/symbols").then((rows) => {
      setSymbols(rows.map((s) => s.symbol));
      setSymbol((cur) => cur || rows[0]?.symbol || "");
    }).catch((e) => setError(String(e)));
  }, []);

  async function run() {
    setBusy(true); setError(null); setResult(null);
    try {
      const r = await api.post<any, Record<string, unknown>>("/api/retest", {
        bank_id: bankId,
        strategy_ids: [],
        symbol,
        timeframe,
        spread_mult: spread,
        slippage_mult: slippage,
        commission_mult: commission,
      });
      setResult(r);
      onDone?.();
    } catch (e) { setError(String(e)); }
    finally { setBusy(false); }
  }

  return (
    <Section title="Retest this bank"
      subtitle="Re-run the stored specs unchanged on another symbol/timeframe or with multiplied costs. Results are written to a separate retest bank.">
      <ErrorBox error={error} />
      <div className="form-grid">
        <Field label="Symbol"><select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
          {symbols.map((s) => <option key={s} value={s}>{s}</option>)}
        </select></Field>
        <Field label="Timeframe"><select value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
          <option value="">Keep each strategy's</option>
          {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
        </select></Field>
        <Field label="Spread ×"><input type="number" step={0.1} min={0} value={spread}
          onChange={(e) => setSpread(Number(e.target.value))} /></Field>
        <Field label="Slippage ×"><input type="number" step={0.1} min={0} value={slippage}
          onChange={(e) => setSlippage(Number(e.target.value))} /></Field>
        <Field label="Commission ×"><input type="number" step={0.1} min={0} value={commission}
          onChange={(e) => setCommission(Number(e.target.value))} /></Field>
      </div>
      <div className="head-actions" style={{ marginTop: 12 }}>
        <button className="btn primary" onClick={run} disabled={!bankId || busy}>
          {busy ? "Retesting…" : "Retest bank"}
        </button>
      </div>
      {result && (
        <>
          <p className="hint" style={{ marginTop: 12 }}>
            New bank <span className="mono">{result.bank_id}</span>: {result.passed}/{result.tested} passed.
          </p>
          <table className="table">
            <thead><tr><th>Strategy</th><th>Market</th><th>Status</th>
              <th className="num">OOS Sharpe</th><th className="num">OOS R/DD</th><th>Reason</th></tr></thead>
            <tbody>
              {result.results.map((r: any) => (
                <tr key={r.strategy_id}>
                  <td className="mono">{r.strategy_id}</td>
                  <td>{r.symbol} {r.timeframe}</td>
                  <td><Badge tone={r.accepted ? "good" : "bad"}>{r.status}</Badge></td>
                  <td className="num">{fmt(r.metrics_oos?.sharpe)}</td>
                  <td className="num">{fmt(r.metrics_oos?.return_dd)}</td>
                  <td className="muted small">{r.reason || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Section>
  );
}

/* Hand-built strategies: validate the JSON against a real backtest, then store
   it in the selected bank (or the hall of fame). */
export function ManualSpecPanel({ bankId, onDone }: {
  bankId: string; onDone?: () => void;
}) {
  const [symbols, setSymbols] = useState<string[]>([]);
  const [symbol, setSymbol] = useState("");
  const [timeframe, setTimeframe] = useState("H4");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState<"" | "check" | "save">("");
  const [check, setCheck] = useState<any | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<SymbolInfo[]>("/api/symbols").then((rows) => {
      setSymbols(rows.map((s) => s.symbol));
      const first = rows[0]?.symbol || "";
      setSymbol((cur) => cur || first);
      setText((cur) => cur || template(first, "H4"));
    }).catch((e) => setError(String(e)));
  }, []);

  function template(sym: string, tf: string) {
    return JSON.stringify({
      schema: 1,
      symbol: sym,
      timeframe: tf,
      direction: "long",
      entry: {
        long: [{
          indicator: "SqStochastic",
          output: "k",
          operator: "cross_above",
          params: { k: 5, d: 3, slowing: 3, ma_method: 0, applied_price: 0 },
          operand: { kind: "level", value: 20 },
        }],
        short: [],
      },
      execution: { orders: [{ type: "market" }], expiry_bars: 0, oco: true },
      exit: {
        conditions: [],
        opposite_signal: "ignore",
        stop_loss: { mode: "stop_loss", type: "atr", atr_period: 14, atr_mult: 3.0 },
        take_profit: { mode: "take_profit", type: "atr", atr_period: 14, atr_mult: 4.0 },
        trailing: { mode: "none" },
        max_bars_in_trade: 120,
        cooldown_bars: 0,
        close_at_session_end: true,
      },
      session: { start_hour: 0, end_hour: 23, close_at_end: true, days: [0, 1, 2, 3, 4] },
      risk: {
        sizing: "fixed_lot", fixed_lot: 0.1, risk_percent: 1.0,
        leverage: 30.0, balance: 10000.0, spread_pips: 0.3,
        commission_per_lot: 0.0, slippage_pips: 0.0,
      },
    }, null, 2);
  }

  function parsed(): any | null {
    try { return JSON.parse(text); }
    catch (e) { setError(`Invalid JSON: ${String(e)}`); return null; }
  }

  async function validate() {
    setError(null); setMessage(null); setCheck(null);
    const spec = parsed();
    if (!spec) return;
    setBusy("check");
    try {
      const r = await api.post<any, Record<string, unknown>>(
        "/api/strategies/validate", { spec, symbol, timeframe });
      setCheck(r);
    } catch (e) { setError(String(e)); }
    finally { setBusy(""); }
  }

  async function save() {
    setError(null); setMessage(null);
    const spec = parsed();
    if (!spec) return;
    setBusy("save");
    try {
      const r = await api.post<any, Record<string, unknown>>(
        "/api/strategies/manual", { spec, bank_id: bankId, symbol, timeframe });
      setMessage(`Stored ${r.strategy_id} in ${r.bank_id}.`);
      onDone?.();
    } catch (e) { setError(String(e)); }
    finally { setBusy(""); }
  }

  return (
    <Section title="New strategy from JSON"
      subtitle="Inspect and edit a spec, backtest it, then store it. Validation never writes; Import adds the strategy to the selected bank (hall of fame when no bank is selected).">
      <ErrorBox error={error} />
      {message && <div className="ok-box">{message}</div>}
      <div className="form-grid">
        <Field label="Symbol"><select value={symbol} onChange={(e) => setSymbol(e.target.value)}>
          {symbols.map((s) => <option key={s} value={s}>{s}</option>)}
        </select></Field>
        <Field label="Timeframe"><select value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
          {TIMEFRAMES.map((t) => <option key={t} value={t}>{t}</option>)}
        </select></Field>
      </div>
      <textarea value={text} onChange={(e) => setText(e.target.value)} spellCheck={false}
        style={{ width: "100%", minHeight: 260, marginTop: 10, fontFamily: "monospace",
                 fontSize: 12, background: "var(--bg-2)", color: "var(--text)",
                 border: "1px solid var(--line)", borderRadius: 6, padding: 10 }} />
      <div className="head-actions" style={{ marginTop: 10 }}>
        <button className="btn" onClick={validate} disabled={busy !== ""}>
          {busy === "check" ? "Backtesting…" : "Validate"}
        </button>
        <button className="btn primary" onClick={save} disabled={busy !== ""}>
          {busy === "save" ? "Storing…" : "Import strategy"}
        </button>
      </div>
      {check && (
        <div style={{ marginTop: 12 }}>
          <Badge tone={check.accepted ? "good" : "warn"}>
            {check.accepted ? "passes gates" : check.reason || "rejected"}
          </Badge>
          <p className="hint">
            {check.symbol} {check.timeframe} · IS {fmt(check.metrics_is?.trades, 0)} trades,
            Sharpe {fmt(check.metrics_is?.sharpe)} · OOS {fmt(check.metrics_oos?.trades, 0)}
            trades, Sharpe {fmt(check.metrics_oos?.sharpe)} · net {pct(check.metrics_all?.net_return)}
          </p>
          <div className="rules">
            {check.rules?.long?.length > 0 && (
              <div><span className="rule-side long">LONG</span>
                <ul>{check.rules.long.map((x: string, i: number) => <li key={i}>{x}</li>)}</ul></div>
            )}
            <div className="rule-line">{check.rules?.stop_loss}</div>
            <div className="rule-line">{check.rules?.take_profit}</div>
          </div>
        </div>
      )}
    </Section>
  );
}
