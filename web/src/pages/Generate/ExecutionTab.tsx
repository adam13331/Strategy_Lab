import React from "react";
import { fmt } from "../../api";
import { DaysPicker, Field, Num, RangeRow, Section, Seg, Toggle } from "../../components";
import type { Config, SymbolInfo } from "../../types";

type Upd = (fn: (c: Config) => void) => void;

/* Entry execution, account/costs and the session window. */
export function ExecutionTab({ config, upd, symbols, go }: {
  config: Config; upd: Upd; symbols: SymbolInfo[]; go?: (page: string) => void;
}) {
  const selectedSymbols = symbols.filter((s) => config.symbols.includes(s.symbol));
  return (
    <>
      <Section title="Entry execution" subtitle="Market fills at the next M1 open. Limit and stop entries become pending orders at a sampled distance.">
        <div className="form-grid">
          <Field label="Order type" className="span-2"
            hint="One per run. Market fills at the next M1 open; limit and stop become pending orders.">
            <div className="chips">
              {(["market", "limit", "stop"] as const).map((t) => (
                <button key={t} className={`chip ${config.orders.types[0] === t ? "active" : ""}`}
                  aria-pressed={config.orders.types[0] === t}
                  onClick={() => upd((c) => { c.orders.types = [t]; })}>
                  {t === "market" ? "Market" : t === "limit" ? "Limit" : "Stop"}</button>
              ))}
            </div>
          </Field>
          <Field label="Max simultaneous orders">
            <Num value={config.orders.max_orders} min={1} max={3}
              onChange={(v) => upd((c) => { c.orders.max_orders = v; })} />
          </Field>
          {config.orders.types[0] !== "market" && (
            <>
              <Field label="Distance">
                <Seg value={config.orders.distance_type}
                  options={[{ value: "fixed", label: "Fixed pips" }, { value: "atr", label: "ATR" }]}
                  onChange={(v) => upd((c) => { c.orders.distance_type = v; })} />
              </Field>
              <Field label="Pending lifetime">
                <span className="param-title">Bars</span>
                <RangeRow min={config.orders.expiry_bars_min} max={config.orders.expiry_bars_max}
                  step={config.orders.expiry_bars_step}
                  onChange={(v) => upd((c) => {
                    c.orders.expiry_bars_min = v.min; c.orders.expiry_bars_max = v.max;
                    c.orders.expiry_bars_step = v.step;
                  })} />
              </Field>
              <Field label="Distance range" className="span-2">
                {config.orders.distance_type === "fixed" ? (
                  <RangeRow min={config.orders.pips_min} max={config.orders.pips_max}
                    step={config.orders.pips_step}
                    onChange={(v) => upd((c) => {
                      c.orders.pips_min = v.min; c.orders.pips_max = v.max; c.orders.pips_step = v.step;
                    })} />
                ) : (
                  <>
                    <span className="param-title">ATR period</span>
                    <RangeRow min={config.orders.atr_period_min} max={config.orders.atr_period_max}
                      step={config.orders.atr_period_step}
                      onChange={(v) => upd((c) => {
                        c.orders.atr_period_min = v.min; c.orders.atr_period_max = v.max;
                        c.orders.atr_period_step = v.step;
                      })} />
                    <span className="param-title">ATR multiple</span>
                    <RangeRow min={config.orders.atr_mult_min} max={config.orders.atr_mult_max}
                      step={config.orders.atr_mult_step}
                      onChange={(v) => upd((c) => {
                        c.orders.atr_mult_min = v.min; c.orders.atr_mult_max = v.max;
                        c.orders.atr_mult_step = v.step;
                      })} />
                  </>
                )}
              </Field>
            </>
          )}
        </div>
      </Section>

      <Section title="Account and costs" subtitle="Position sizing and the execution cost model.">
        <div className="form-grid">
          <Field label="Sizing">
            <Seg value={config.risk.sizing}
              options={[{ value: "fixed_lot", label: "Fixed lot" }, { value: "risk_percent", label: "Risk %" }]}
              onChange={(v) => upd((c) => { c.risk.sizing = v; })} />
          </Field>
          {config.risk.sizing === "fixed_lot" ? (
            <Field label="Lot size">
              <Num value={config.risk.fixed_lot} step={0.01} min={0.01}
                onChange={(v) => upd((c) => { c.risk.fixed_lot = v; })} />
            </Field>
          ) : (
            <Field label="Risk per trade">
              <Num value={config.risk.risk_percent} step={0.1} min={0.01} suffix="%"
                onChange={(v) => upd((c) => { c.risk.risk_percent = v; })} />
            </Field>
          )}
          <Field label="Initial balance">
            <Num value={config.risk.balance} step={1000} min={100}
              onChange={(v) => upd((c) => { c.risk.balance = v; })} />
          </Field>
          <Field label="Leverage cap">
            <Num value={config.risk.leverage} min={1} suffix="x"
              onChange={(v) => upd((c) => { c.risk.leverage = v; })} />
          </Field>
                    <Field label="Costs from the Data page" className="span-2"
            hint="Spread and slippage are averaged from the M1 bar data (Spread/Slippage CSV columns). Commission is from the instrument record saved on the Data page.">
            {selectedSymbols.length ? (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Symbol</th><th className="num">Spread (pips)</th>
                      <th className="num">Slippage (pips)</th>
                      <th className="num">Commission / lot</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedSymbols.map((s) => {
                      const inst = s.instrument;
                      const spread = s.avg_spread ?? inst?.spread_pips ?? 0;
                      const slippage = s.avg_slippage ?? inst?.slippage_pips ?? 0;
                      return (
                        <tr key={s.symbol}>
                          <td className="mono">{s.symbol}</td>
                          <td className="num">{fmt(spread, 2)}</td>
                          <td className="num">{fmt(slippage, 2)}</td>
                          <td className="num">{fmt(inst?.commission_per_lot ?? 0, 2)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <span className="muted">Select a symbol to see its saved costs.</span>
            )}
            {go && (
              <div style={{ marginTop: 8 }}>
                <button className="btn tiny ghost" onClick={() => go("data")}>
                  Change costs on the Data page
                </button>
              </div>
            )}
          </Field>
        </div>
      </Section>

      <Section title="Session" subtitle="No new entries outside the window; open trades close at the end hour.">
        <div className="form-grid">
          <Field label="Start hour (UTC)">
            <Num value={config.session.start_hour} min={0} max={23}
              onChange={(v) => upd((c) => { c.session.start_hour = v; })} />
          </Field>
          <Field label="End hour (UTC)">
            <Num value={config.session.end_hour} min={0} max={23}
              onChange={(v) => upd((c) => { c.session.end_hour = v; })} />
          </Field>
          <Field label="Close at end">
            <Toggle value={config.session.close_at_end}
              onChange={(v) => upd((c) => { c.session.close_at_end = v; })} label="Force close" />
          </Field>
          <Field label="Days traded" className="span-2">
            <DaysPicker days={config.session.days} onChange={(d) => upd((c) => { c.session.days = d; })} />
          </Field>
        </div>
      </Section>
    </>
  );
}
