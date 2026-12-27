import React from "react";
import { Field, Num, RangeRow, Section, Seg, Toggle } from "../../components";
import type { Config, Trailing } from "../../types";
import { PolicyEditor } from "./PolicyEditor";

type Upd = (fn: (c: Config) => void) => void;

/* Rule shape plus the stop-loss, take-profit and trailing-stop policies. */
export function RulesTab({ config, upd }: { config: Config; upd: Upd }) {
  return (
    <>
      <Section title="Rule shape" subtitle="How many conditions a strategy may use and how positions exit.">
        <div className="form-grid">
          <Field label="Entry rules (min-max)">
            <RangeRow min={config.rules.entry.min} max={config.rules.entry.max} step={1}
              onChange={(v) => upd((c) => { c.rules.entry.min = v.min; c.rules.entry.max = v.max; })} />
          </Field>
          <Field label="Exit rules (min-max)">
            <RangeRow min={config.rules.exit.min} max={config.rules.exit.max} step={1}
              onChange={(v) => upd((c) => { c.rules.exit.min = v.min; c.rules.exit.max = v.max; })} />
          </Field>
          <Field label="Max condition shift">
            <Num value={config.rules.max_shift} min={0} max={8}
              onChange={(v) => upd((c) => { c.rules.max_shift = v; })} />
          </Field>
          <Field label="Opposite entry signal" className="span-2">
            <Seg value={config.opposite_signal}
              options={[{ value: "ignore", label: "Ignore" }, { value: "reverse", label: "Reverse" },
                { value: "ignore_or_reverse", label: "Either" }]}
              onChange={(v) => upd((c) => { c.opposite_signal = v; })} />
          </Field>
        </div>
      </Section>
      <div className="policy-grid">
        <PolicyEditor title="Stop loss" subtitle="Always, never, or sampled per strategy."
          policy={config.stop_loss} onChange={(p) => upd((c) => { c.stop_loss = p; })} />
        <PolicyEditor title="Take profit" subtitle="Fixed pips or an ATR multiple."
          policy={config.take_profit} onChange={(p) => upd((c) => { c.take_profit = p; })} />
        <div className="policy">
          <div className="policy-head">
            <div><h3>Trailing stop</h3><p>ATR based, only when enabled.</p></div>
            <Toggle value={config.trailing.mode === "use"}
              label={config.trailing.mode === "use" ? "On" : "Off"}
              onChange={(v) => upd((c) => {
                c.trailing = { ...c.trailing, mode: v ? "use" : "none" } as Trailing;
              })} />
          </div>
          {config.trailing.mode === "use" && (
            <div className="policy-body">
              <div className="param-block">
                <span className="param-title">ATR period</span>
                <RangeRow min={config.trailing.atr_period_min} max={config.trailing.atr_period_max}
                  step={config.trailing.atr_period_step}
                  onChange={(v) => upd((c) => {
                    c.trailing.atr_period_min = v.min; c.trailing.atr_period_max = v.max;
                    c.trailing.atr_period_step = v.step;
                  })} />
                <span className="param-title">ATR multiple</span>
                <RangeRow min={config.trailing.atr_mult_min} max={config.trailing.atr_mult_max}
                  step={config.trailing.atr_mult_step}
                  onChange={(v) => upd((c) => {
                    c.trailing.atr_mult_min = v.min; c.trailing.atr_mult_max = v.max;
                    c.trailing.atr_mult_step = v.step;
                  })} />
              </div>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
