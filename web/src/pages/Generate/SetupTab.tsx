import React, { useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { Badge, Field, Num, Section, Seg, SymbolStatCards } from "../../components";
import type { Config, SymbolInfo } from "../../types";

const TFS = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];

const DEFAULT_SPLIT = {
  purge_days: 2,
  quick_checks: {
    enabled: true, start_bar: true, start_bar_offsets: 2, start_bar_min_shift_pct: 10,
    max_sharpe_drop_pct: 40, cost_multiplier: 2, cost_max_sharpe_drop_pct: 50,
    skip_trade_pct: 0.1, skip_max_net_drop_pct: 50,
  },
};

type Upd = (fn: (c: Config) => void) => void;

/* A symbol is offered only when its M1 data and stored source CSV exist. */
const hasData = (s: SymbolInfo) =>
  s.rows > 0 && s.has_data !== false &&
  (s.has_source_data ?? s.symbol.endsWith(".TICK"));

/* Markets, search target and the in-sample/out-of-sample split. */
export function SetupTab({ config, upd, symbols, refresh, go }: {
  config: Config; upd: Upd; symbols: SymbolInfo[];
  refresh: () => Promise<void>; go: (p: string) => void;
}) {
  const [buildingTf, setBuildingTf] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const split = config.split ?? DEFAULT_SPLIT;
  const available = useMemo(() => symbols.filter(hasData), [symbols]);

  useEffect(() => {
    const ids = new Set(available.map((s) => s.symbol));
    const stale = config.symbols.some((sym) => !ids.has(sym));
    if (!stale) return;
    upd((c) => {
      c.symbols = c.symbols.filter((sym) => ids.has(sym));
      if (c.symbols.length === 0 && available.length) {
        c.symbols = [available[0].symbol];
      }
    });
  }, [available, config.symbols, upd]);

  const missingTf = useMemo(() => {
    if (config.timeframe === "M1") return [];
    return config.symbols.filter((sym) => {
      const info = available.find((s) => s.symbol === sym);
      return info && !(info.bar_caches || []).some((b) => b.timeframe === config.timeframe);
    });
  }, [available, config.symbols, config.timeframe]);

  const selectedInfos = available.filter((s) => config.symbols.includes(s.symbol));

  async function buildTimeframe() {
    setBuildingTf(true); setError(null); setMessage(null);
    try {
      for (const sym of missingTf) {
        await api.post("/api/data/resample", { symbol: sym, timeframes: [config.timeframe] });
      }
      setMessage(`Built ${config.timeframe} bars for ${missingTf.join(", ")}`);
      await refresh();
    } catch (e) { setError(String(e)); }
    setBuildingTf(false);
  }

  return (
    <>
      {error && <div className="error-box">{error}</div>}
      {message && <div className="ok-box">{message}</div>}

      <Section title="Markets" subtitle="Signals are computed on the selected timeframe; every fill is simulated on the M1 series.">
        <div className="form-grid">
          <Field label="Symbols" className="span-2"
            hint="Imported instruments only. Add or import data on the Data page.">
            <div className="chips">
              {available.map((s) => (
                <button key={s.symbol}
                  className={`chip ${config.symbols.includes(s.symbol) ? "active" : ""}`}
                  aria-pressed={config.symbols.includes(s.symbol)}
                  onClick={() => upd((c) => {
                    c.symbols = c.symbols.includes(s.symbol)
                      ? c.symbols.filter((x) => x !== s.symbol)
                      : [...c.symbols, s.symbol];
                  })}>{s.symbol}</button>
              ))}
              {available.length === 0 && <span className="muted">No instruments with data yet</span>}
            </div>
            <div style={{ marginTop: 8 }}>
              <button className="btn tiny ghost" onClick={() => go("data")}>Manage data</button>
            </div>
            {selectedInfos.length > 0 && (
              <div className="symbol-data-list">
                {selectedInfos.map((s) => (
                  <div key={s.symbol} className="symbol-data-block">
                    <div className="symbol-data-head">
                      <strong className="mono">{s.symbol}</strong>
                    </div>
                    <SymbolStatCards info={s} />
                  </div>
                ))}
              </div>
            )}
            {missingTf.length > 0 && (
              <div className="inline-note">
                <Badge tone="warn">{config.timeframe} bars missing</Badge>
                <span className="muted">{missingTf.join(", ")}</span>
                <button className="btn tiny" onClick={buildTimeframe} disabled={buildingTf}>
                  {buildingTf ? "Building…" : `Build ${config.timeframe}`}
                </button>
              </div>
            )}
          </Field>
          <Field label="Timeframe">
            <select value={config.timeframe} onChange={(e) => upd((c) => { c.timeframe = e.target.value; })}>
              {TFS.map((t) => <option key={t}>{t}</option>)}
            </select>
          </Field>
          <Field label="Direction">
            <Seg value={config.direction}
              options={[{ value: "long", label: "Long" }, { value: "short", label: "Short" },
                { value: "both", label: "Both" }]}
              onChange={(v) => upd((c) => { c.direction = v; })} />
          </Field>
          <Field label="Fills" hint="Every fill, stop, target and trailing step is simulated on the 1-minute bars between signal closes, like MT5's 1 minute OHLC model.">
            <select value={config.model ?? 1} onChange={(e) => upd((c) => {
              const v = Number(e.target.value);
              c.model = v; c.generation_model = v; c.backtest_quality = v; c.modelling_quality = v;
              c.generation_quality = v === 1 ? "1min_ohlc" : String(v);
              c.quality = c.generation_quality;
            })}>
              <option value={1}>1 minute OHLC</option>
            </select>
          </Field>
        </div>
      </Section>

      <Section title="Search target" subtitle="The run loops until the target is reached or you stop it. There is no attempt cap. Each new run picks a fresh random seed, so it starts from a new part of the search space.">
        <div className="form-grid">
          <Field label="Accepted target">
            <Num value={config.target_accepted} min={1} step={10}
              onChange={(v) => upd((c) => { c.target_accepted = v; })} />
          </Field>
        </div>
      </Section>

      <Section title="Holdout split" subtitle="History is split once by time: in-sample first, then the out-of-sample tail. Both segments must pass the acceptance gates.">
        <div className="form-grid">
          <Field label="Out-of-sample share" hint="Last N% of each instrument.">
            <div className="slider-row">
              <input type="range" min={10} max={60} step={5} value={config.oos_pct}
                onChange={(e) => upd((c) => { c.oos_pct = Number(e.target.value); })} />
              <Num value={config.oos_pct} min={10} max={60} step={5} suffix="%"
                onChange={(v) => upd((c) => { c.oos_pct = v; })} />
            </div>
          </Field>
          <Field label="no-trade gap" hint="Days without entries before the OOS boundary.">
            <Num value={split.purge_days} min={0} max={30} step={1} suffix="d"
              onChange={(v) => upd((c) => { c.split = { ...(c.split ?? split), purge_days: v }; })} />
          </Field>
        </div>
      </Section>
    </>
  );
}
