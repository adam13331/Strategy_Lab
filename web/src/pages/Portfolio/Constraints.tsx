import React from "react";
import { Field, Num, Section } from "../../components";

/* The limits that decide which strategies can share a portfolio. The profile
   above supplies the scoring rules and its thresholds; these three control the
   selection itself. */
export function Constraints({ maxCorr, setMaxCorr, minStrategies,
  setMinStrategies, maxStrategies, setMaxStrategies, composing, canCompose,
  onCompose }: {
  maxCorr: number;
  setMaxCorr: (value: number) => void;
  minStrategies: number;
  setMinStrategies: (value: number) => void;
  maxStrategies: number;
  setMaxStrategies: (value: number) => void;
  composing: boolean;
  canCompose: boolean;
  onCompose: () => void;
}) {
  return (
    <Section title="Constraints"
      subtitle="Correlation is measured on monthly profit/loss. Strategies that breach the limit or fall outside the count are left out.">
      <div className="form-grid">
        <Field label="Max monthly correlation"
          hint="Highest allowed absolute correlation of monthly P&L with the strategies already in the portfolio.">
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
