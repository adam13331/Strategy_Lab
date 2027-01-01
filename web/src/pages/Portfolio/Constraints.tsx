import React from "react";
import { Field, Num, Section, Toggle } from "../../components";

/* The limits that decide which strategies can share a portfolio and how
   the weight shuffles are generated. */
export function Constraints({ maxCorr, setMaxCorr, minStrategies,
  setMinStrategies, maxStrategies, setMaxStrategies, weightShuffles,
  setWeightShuffles, exposure, setExposure, useVolTarget, setUseVolTarget,
  volTarget, setVolTarget, maxP95Dd, setMaxP95Dd,
  maxSymbolWeight, setMaxSymbolWeight,
  costBps, setCostBps, benchmarkSymbol, setBenchmarkSymbol,
  participationRate, setParticipationRate,
  composing, canCompose, onCompose }: {
  maxCorr: number;
  setMaxCorr: (value: number) => void;
  minStrategies: number;
  setMinStrategies: (value: number) => void;
  maxStrategies: number;
  setMaxStrategies: (value: number) => void;
  weightShuffles: number;
  setWeightShuffles: (value: number) => void;
  exposure: number;
  setExposure: (value: number) => void;
  useVolTarget: boolean;
  setUseVolTarget: (value: boolean) => void;
  volTarget: number;
  setVolTarget: (value: number) => void;
  maxP95Dd: number;
  setMaxP95Dd: (value: number) => void;
  maxSymbolWeight: number;
  setMaxSymbolWeight: (value: number) => void;
  costBps: number;
  setCostBps: (value: number) => void;
  benchmarkSymbol: string;
  setBenchmarkSymbol: (value: string) => void;
  participationRate: number;
  setParticipationRate: (value: number) => void;
  composing: boolean;
  canCompose: boolean;
  onCompose: () => void;
}) {
  return (
    <Section title="Constraints"
      subtitle="Correlation is measured on daily returns. Strategies that breach the limit or fall outside the count are left out.">
      <div className="form-grid">
        <Field label="Max daily correlation"
          hint="Highest allowed absolute correlation of daily returns with the strategies already in the portfolio.">
          <div className="slider-row">
            <input type="range" min={0.05} max={0.95} step={0.05}
              value={maxCorr} onChange={(e) => setMaxCorr(Number(e.target.value))} />
            <Num value={maxCorr} min={0} max={0.99} step={0.05}
              onChange={setMaxCorr} />
          </div>
        </Field>
        <Field label="Min strategies"
          hint="Minimum number of strategies that must survive the correlation limit.">
          <div className="slider-row">
            <input type="range" min={1} max={50} step={1}
              value={minStrategies} onChange={(e) => setMinStrategies(Number(e.target.value))} />
            <Num value={minStrategies} min={1} max={50} step={1}
              onChange={setMinStrategies} />
          </div>
        </Field>
        <Field label="Max strategies"
          hint="Cap on how many strategies can end up in the portfolio.">
          <div className="slider-row">
            <input type="range" min={1} max={50} step={1}
              value={maxStrategies} onChange={(e) => setMaxStrategies(Number(e.target.value))} />
            <Num value={maxStrategies} min={1} max={50} step={1}
              onChange={setMaxStrategies} />
          </div>
        </Field>
        <Field label="Weight shuffles"
          hint="How many random weight sets to compare. Each set respects every strategy's min and max weight.">
          <Num value={weightShuffles} min={1} max={200} step={1}
            onChange={setWeightShuffles} />
        </Field>
        <Field label="Volatility target"
          hint="When on, each candidate is scaled to this annual volatility. Exposure is capped at 2.0×.">
          <div className="row-actions">
            <Toggle value={useVolTarget} onChange={setUseVolTarget}
              label={useVolTarget ? "On" : "Off"} />
            <Num value={volTarget} min={1} max={100} step={1}
              onChange={setVolTarget} suffix="%" />
          </div>
        </Field>
        <Field label="Fixed exposure"
          hint="Used when volatility target is off. 1.0 means normal sizing.">
          <Num value={exposure} min={0.01} max={2} step={0.05}
            onChange={setExposure} />
        </Field>
        <Field label="Max p95 drawdown %"
          hint="Each weight set's exposure and risk percentages are scaled down so the trade-shuffle p95 drawdown does not exceed this limit. 0 = no limit.">
          <Num value={maxP95Dd} min={0} max={100} step={1}
            onChange={setMaxP95Dd} suffix="%" />
        </Field>
        <Field label="Max weight per symbol %"
          hint="Highest total weight for strategies on one symbol. 100 = no cap. All weight sets must meet this limit.">
          <Num value={maxSymbolWeight} min={1} max={100} step={1}
            onChange={setMaxSymbolWeight} suffix="%" />
        </Field>
        <Field label="Rebalance cost (bps)"
          hint="Cost per unit of monthly rebalance turnover, in basis points. 0 = off.">
          <Num value={costBps} min={0} max={100} step={1}
            onChange={setCostBps} />
        </Field>
        <Field label="Benchmark symbol"
          hint="Optional symbol for alpha, beta and tracking error. Empty = no benchmark.">
          <input type="text" value={benchmarkSymbol}
            placeholder="None"
            onChange={(e) => setBenchmarkSymbol(e.target.value)} />
        </Field>
        <Field label="Capacity participation %"
          hint="Share of average daily volume used for the capacity estimate. 1% = default.">
          <Num value={participationRate} min={0.01} max={50} step={0.1}
            onChange={setParticipationRate} suffix="%" />
        </Field>
        <div className="form-action">
          <button className="btn primary" onClick={onCompose}
            disabled={composing || !canCompose}>
            {composing ? "Composing…" : "Compose portfolio"}
          </button>
        </div>
      </div>
    </Section>
  );
}
