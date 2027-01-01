import React, { useEffect, useState } from "react";
import { api, fmt } from "../../api";
import { Badge, ErrorBox, Field, Num, Section } from "../../components";
import { Constraints } from "./Constraints";
import { PermanentStrategies, type PermanentStrategy } from "./Mt5Strategies";
import { PortfolioResults } from "./Results";
import type { Composed, Portfolio, PortfolioRunPayload, PropRules, WeightBound } from "./types";

type ComposeBody = {
  strategy_ids: string[];
  max_corr: number;
  vol_target: number;
  use_vol_target: boolean;
  min_strategies: number;
  max_strategies: number;
  weight_bounds: Record<string, { min: number; max: number }>;
  weight_shuffles: number;
  exposure: number;
  prop_rules: PropRules;
  shuffle_rounds: number;
  max_p95_dd: number;
  max_symbol_weight: number;
  cost_bps: number;
  benchmark_symbol: string;
  participation_rate: number;
};

type ComposeSnapshot = {
  result: Composed | null;
  composing: boolean;
  error: string | null;
};

/* The composed result lives in a module store so leaving the page and coming
   back keeps the portfolio.  A compose call that is still running when the
   page unmounts writes its result here, and the next mount shows it. */
let composeSnapshot: ComposeSnapshot = { result: null, composing: false, error: null };
const composeListeners = new Set<() => void>();
function setComposeSnapshot(patch: Partial<ComposeSnapshot>) {
  composeSnapshot = { ...composeSnapshot, ...patch };
  composeListeners.forEach((fn) => fn());
}

type CachedForm = {
  selected: string[];
  bounds: Record<string, WeightBound>;
  exposure: number;
  useVolTarget: boolean;
  volTarget: number;
  maxCorr: number;
  minStrategies: number;
  maxStrategies: number;
  weightShuffles: number;
  propRules: PropRules;
  shuffleRounds: number;
  maxP95Dd: number;
  maxSymbolWeight: number;
  costBps: number;
  benchmarkSymbol: string;
  participationRate: number;
};
let cachedForm: CachedForm | null = null;

const DEFAULT_PROP: PropRules = {
  profit_target_pct: 10,
  max_daily_loss_pct: 5,
  max_total_loss_pct: 10,
  min_trading_days: 0,
  max_days: 30,
  rounds: 1000,
};

/* The portfolio page container: archived strategies with weight limits,
   bounded weight shuffles, prop-firm simulation and export. */
export function PortfolioPage({ onRunMt5 }: {
  onRunMt5?: (payload: PortfolioRunPayload) => void;
}) {
  const cached = cachedForm;
  const [rows, setRows] = useState<PermanentStrategy[]>([]);
  const [rowsLoading, setRowsLoading] = useState(true);
  const [selected, setSelected] = useState<string[]>(cached?.selected ?? []);
  const [bounds, setBounds] = useState<Record<string, WeightBound>>(cached?.bounds ?? {});
  const [exposure, setExposure] = useState(cached?.exposure ?? 1);
  const [useVolTarget, setUseVolTarget] = useState(cached?.useVolTarget ?? false);
  const [volTarget, setVolTarget] = useState(cached?.volTarget ?? 12);

  const [maxCorr, setMaxCorr] = useState(cached?.maxCorr ?? 0.5);
  const [minStrategies, setMinStrategies] = useState(cached?.minStrategies ?? 1);
  const [maxStrategies, setMaxStrategies] = useState(cached?.maxStrategies ?? 12);
  const [weightShuffles, setWeightShuffles] = useState(cached?.weightShuffles ?? 30);
  const [propRules, setPropRules] = useState<PropRules>(cached?.propRules ?? DEFAULT_PROP);
  const [shuffleRounds, setShuffleRounds] = useState(cached?.shuffleRounds ?? 2000);
  const [maxP95Dd, setMaxP95Dd] = useState(cached?.maxP95Dd ?? 20);
  const [maxSymbolWeight, setMaxSymbolWeight] = useState(
    cached?.maxSymbolWeight ?? 100);
  const [costBps, setCostBps] = useState(cached?.costBps ?? 0);
  const [benchmarkSymbol, setBenchmarkSymbol] = useState(
    cached?.benchmarkSymbol ?? "");
  const [participationRate, setParticipationRate] = useState(
    cached?.participationRate ?? 1);
  const [composing, setComposing] = useState(composeSnapshot.composing);
  const [result, setResult] = useState<Composed | null>(composeSnapshot.result);
  const [exporting, setExporting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(composeSnapshot.error);

  async function loadStrategies() {
    setRowsLoading(true);
    try {
      const list = await api.get<PermanentStrategy[]>("/api/portfolio/permanent/strategies");
      setRows(list);
      setSelected((cur) => {
        const ids = new Set(list.map((r) => r.strategy_id));
        return cur.filter((id) => ids.has(id));
      });
    } catch (e) { setError(String(e)); }
    setRowsLoading(false);
  }

  useEffect(() => { loadStrategies(); }, []);

  useEffect(() => {
    const sync = () => {
      setResult(composeSnapshot.result);
      setComposing(composeSnapshot.composing);
      setError(composeSnapshot.error);
    };
    composeListeners.add(sync);
    sync();
    return () => { composeListeners.delete(sync); };
  }, []);

  useEffect(() => {
    cachedForm = {
      selected, bounds, exposure, useVolTarget, volTarget, maxCorr,
      minStrategies, maxStrategies, weightShuffles, propRules,
      shuffleRounds, maxP95Dd, maxSymbolWeight, costBps,
      benchmarkSymbol, participationRate,
    };
  }, [selected, bounds, exposure, useVolTarget, volTarget, maxCorr,
      minStrategies, maxStrategies, weightShuffles, propRules,
      shuffleRounds, maxP95Dd, maxSymbolWeight, costBps,
      benchmarkSymbol, participationRate]);

  function defaultBound(id: string): WeightBound {
    setBounds((cur) => cur[id] ? cur : { ...cur, [id]: { min: 0, max: 100 } });
    return { min: 0, max: 100 };
  }

  function toggle(id: string) {
    setSelected((cur) => {
      if (cur.includes(id)) return cur.filter((x) => x !== id);
      return [...cur, id];
    });
    defaultBound(id);
  }

  function setBound(id: string, side: "min" | "max", value: number) {
    const v = Math.max(0, Math.min(100, Number.isFinite(value) ? value : 0));
    setBounds((cur) => ({
      ...cur,
      [id]: { ...(cur[id] || { min: 0, max: 100 }), [side]: v },
    }));
  }

  function setProp(patch: Partial<PropRules>) {
    setPropRules((p) => ({ ...p, ...patch }));
  }

  async function compose() {
    if (!selected.length) { setError("Select at least one strategy"); return; }
    setComposeSnapshot({ composing: true, error: null, result: null });
    try {
      const body: ComposeBody = {
        strategy_ids: selected,
        max_corr: maxCorr,
        vol_target: volTarget / 100,
        use_vol_target: useVolTarget,
        min_strategies: minStrategies,
        max_strategies: maxStrategies,
        weight_bounds: Object.fromEntries(selected.map((id) => [id, {
          min: (bounds[id]?.min ?? 0) / 100,
          max: (bounds[id]?.max ?? 100) / 100,
        }])),
        weight_shuffles: weightShuffles,
        exposure,
        prop_rules: propRules,
        shuffle_rounds: shuffleRounds,
        max_p95_dd: maxP95Dd,
        max_symbol_weight: maxSymbolWeight / 100,
        cost_bps: costBps,
        benchmark_symbol: benchmarkSymbol.trim(),
        participation_rate: participationRate / 100,
      };
      const r = await api.post<Composed, ComposeBody>(
        "/api/portfolio/compose-permanent", body);
      setComposeSnapshot({ result: r, composing: false, error: null });
    } catch (e) {
      setComposeSnapshot({ composing: false, error: String(e) });
    }
  }

  async function exportEa(p: Portfolio) {
    if (!result) return;
    setExporting(p.id); setError(null);
    try {
      const r = await fetch("/api/portfolio/export-permanent-ea", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          strategy_ids: result.selected,
          weights: p.weights,
          exposure: p.metrics.exposure ?? 1,
        }),
      });
      if (!r.ok) {
        let text = r.statusText;
        try {
          const j = await r.json();
          text = j.detail || j.error || JSON.stringify(j);
        } catch { text = await r.text(); }
        throw new Error(text);
      }
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const alphabet = "abcdefghijklmnopqrstuvwxyz0123456789";
      let suffix = "";
      for (let i = 0; i < 16; i += 1) {
        suffix += alphabet[Math.floor(Math.random() * alphabet.length)];
      }
      const a = document.createElement("a");
      a.href = url;
      a.download = `portfolio_${suffix}.mq5`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) { setError(String(e)); }
    setExporting(null);
  }

  function runInMt5(p: Portfolio) {
    if (!result || !onRunMt5) return;
    const first = result.strategies.find((s) => s.strategy_id === result.selected[0]);
    const symbols = Array.from(new Set(result.selected
      .map((sid) => result.strategies.find((s) => s.strategy_id === sid)?.symbol || "")
      .filter(Boolean)));
    onRunMt5({
      strategy_ids: result.selected,
      weights: p.weights,
      exposure: p.metrics.exposure ?? 1,
      label: p.label,
      symbol: first?.symbol || symbols[0] || "",
      symbols,
    });
  }

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Portfolio Composer</h1>
          <p>
            Build low-correlation portfolios from strategies in permanent storage.
            Set a minimum and maximum weight for each strategy, then compare
            shuffled weight sets, trade-shuffle drawdown and prop-firm pass rates.
            Export one multi-symbol, multi-strategy Expert Advisor or test it in
            the MT5 Backtester.
          </p>
        </div>
        <div className="head-actions">
          {result && (
            <Badge tone="accent">
              {result.selected.length} strategies · avg corr {fmt(result.avg_corr, 2)}
            </Badge>
          )}
        </div>
      </header>

      <ErrorBox error={error} />

      <PermanentStrategies rows={rows} loading={rowsLoading} selected={selected}
        onToggle={toggle}
        onSelectAll={() => {
          const ids = rows.map((r) => r.strategy_id);
          setSelected(ids);
          setBounds((cur) => {
            const next = { ...cur };
            for (const id of ids) if (!next[id]) next[id] = { min: 0, max: 100 };
            return next;
          });
        }}
        onClear={() => setSelected([])}
        bounds={bounds} onBound={setBound} />

      <Section title="Prop-firm rules and simulation"
        subtitle="The pass rate bootstraps historical daily returns many times against these rules. Trade shuffle reports the 95% drawdown level.">
        <div className="form-grid">
          <Field label="Profit target %">
            <Num value={propRules.profit_target_pct} min={0.1} step={0.5}
              onChange={(v) => setProp({ profit_target_pct: v })} />
          </Field>
          <Field label="Max daily loss %">
            <Num value={propRules.max_daily_loss_pct} min={0.1} step={0.5}
              onChange={(v) => setProp({ max_daily_loss_pct: v })} />
          </Field>
          <Field label="Max total loss %">
            <Num value={propRules.max_total_loss_pct} min={0.1} step={0.5}
              onChange={(v) => setProp({ max_total_loss_pct: v })} />
          </Field>
          <Field label="Min trading days">
            <Num value={propRules.min_trading_days} min={0} step={1}
              onChange={(v) => setProp({ min_trading_days: v })} />
          </Field>
          <Field label="Max evaluation days">
            <Num value={propRules.max_days} min={1} step={1}
              onChange={(v) => setProp({ max_days: v })} />
          </Field>
          <Field label="Pass-rate rounds">
            <Num value={propRules.rounds} min={50} max={20000} step={50}
              onChange={(v) => setProp({ rounds: v })} />
          </Field>
          <Field label="Trade-shuffle rounds">
            <Num value={shuffleRounds} min={50} max={20000} step={50}
              onChange={setShuffleRounds} />
          </Field>
        </div>
      </Section>

      <Constraints maxCorr={maxCorr} setMaxCorr={setMaxCorr}
        minStrategies={minStrategies} setMinStrategies={setMinStrategies}
        maxStrategies={maxStrategies} setMaxStrategies={setMaxStrategies}
        weightShuffles={weightShuffles} setWeightShuffles={setWeightShuffles}
        exposure={exposure} setExposure={setExposure}
        useVolTarget={useVolTarget} setUseVolTarget={setUseVolTarget}
        volTarget={volTarget} setVolTarget={setVolTarget}
        maxP95Dd={maxP95Dd} setMaxP95Dd={setMaxP95Dd}
        maxSymbolWeight={maxSymbolWeight}
        setMaxSymbolWeight={setMaxSymbolWeight}
        costBps={costBps} setCostBps={setCostBps}
        benchmarkSymbol={benchmarkSymbol}
        setBenchmarkSymbol={setBenchmarkSymbol}
        participationRate={participationRate}
        setParticipationRate={setParticipationRate}
        composing={composing} canCompose={selected.length > 0}
        onCompose={() => { compose(); }} />

      {result && (
        <PortfolioResults result={result}
          onExport={exportEa} exporting={exporting}
          onBacktest={onRunMt5 ? runInMt5 : undefined} />
      )}
    </div>
  );
}
