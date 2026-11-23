import React from "react";
import { RangeRow, Seg } from "../../components";
import type { Policy } from "../../types";

/* One exit policy (stop loss or take profit): always / never / may use, with a
   fixed-pip or ATR range. */
export function PolicyEditor({ title, subtitle, policy, onChange }: {
  title: string; subtitle: string; policy: Policy; onChange: (p: Policy) => void;
}) {
  const set = (patch: Partial<Policy>) => onChange({ ...policy, ...patch });
  return (
    <div className="policy">
      <div className="policy-head">
        <div><h3>{title}</h3><p>{subtitle}</p></div>
        <Seg value={policy.mode}
          options={[{ value: "always", label: "Always" }, { value: "never", label: "Never" },
            { value: "may", label: "May use" }]}
          onChange={(v) => set({ mode: v })} />
      </div>
      {policy.mode !== "never" && (
        <div className="policy-body">
          <Seg value={policy.type} small
            options={[{ value: "fixed", label: "Fixed pips" }, { value: "atr", label: "ATR" }]}
            onChange={(v) => set({ type: v })} />
          {policy.type === "fixed" ? (
            <div className="param-block">
              <span className="param-title">Pips range</span>
              <RangeRow min={policy.pips_min} max={policy.pips_max} step={policy.pips_step}
                onChange={(v) => set({ pips_min: v.min, pips_max: v.max, pips_step: v.step })} />
            </div>
          ) : (
            <div className="param-block">
              <span className="param-title">ATR period</span>
              <RangeRow min={policy.atr_period_min} max={policy.atr_period_max} step={policy.atr_period_step}
                onChange={(v) => set({ atr_period_min: v.min, atr_period_max: v.max, atr_period_step: v.step })} />
              <span className="param-title">ATR multiple</span>
              <RangeRow min={policy.atr_mult_min} max={policy.atr_mult_max} step={policy.atr_mult_step}
                onChange={(v) => set({ atr_mult_min: v.min, atr_mult_max: v.max, atr_mult_step: v.step })} />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
