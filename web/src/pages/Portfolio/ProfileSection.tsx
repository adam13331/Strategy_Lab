import React from "react";
import { fmt } from "../../api";
import { Section } from "../../components";
import type { ProfileDef } from "./types";

export type RuleCfg = { op: string; threshold: number; weight: number };

/* One editable metrics table: every imported metric with direction,
   threshold and weight. Weight 0 keeps the metric visible but unscored. */
export function ProfileSection({ profile, rules, setRules, onReset }: {
  profile: ProfileDef | null;
  rules: Record<string, RuleCfg>;
  setRules: React.Dispatch<React.SetStateAction<Record<string, RuleCfg>>>;
  onReset: () => void;
}) {
  if (!profile) return null;
  const active = Object.values(rules).filter((r) => (r?.weight ?? 0) > 0).length;
  const update = (key: string, patch: Partial<RuleCfg>) => {
    setRules((prev) => ({ ...prev, [key]: { ...prev[key], ...patch } }));
  };
  return (
    <Section title="Custom profile"
      subtitle={profile.subtitle}
      right={
        <div className="head-actions">
          <span className="muted small">{active} weighted metrics</span>
          <button className="btn tiny" onClick={onReset}>Reset defaults</button>
        </div>
      }>
      <div style={{ overflowX: "auto" }}>
        <table className="table">
          <thead>
            <tr><th>Metric</th><th>Rule</th><th>Threshold</th>
              <th>Weight</th><th>Notes</th></tr>
          </thead>
          <tbody>
            {profile.rules.map((r) => {
              const cur = rules[r.key] || { op: r.op, threshold: r.threshold, weight: r.weight };
              const weighted = (cur.weight ?? 0) > 0;
              return (
                <tr key={r.key} style={{ opacity: weighted ? 1 : 0.6 }}>
                  <td>{r.label}</td>
                  <td>
                    <select className="mono" value={cur.op}
                      onChange={(e) => update(r.key, { op: e.target.value })}>
                      <option value=">=">&gt;=</option>
                      <option value="<=">&lt;=</option>
                    </select>
                  </td>
                  <td className="mono">
                    <input type="number" step={0.1} className="mono"
                      style={{ width: 92 }}
                      value={String(cur.threshold ?? "")}
                      onChange={(e) => update(r.key, {
                        threshold: e.target.value === "" ? 0 : Number(e.target.value),
                      })} />
                    <span className="muted"> {r.unit}</span>
                  </td>
                  <td className="mono">
                    <input type="number" step={1} min={0} className="mono"
                      style={{ width: 76 }}
                      value={String(cur.weight ?? 0)}
                      onChange={(e) => update(r.key, {
                        weight: Math.max(0, Number(e.target.value) || 0),
                      })} />
                  </td>
                  <td className="muted small">
                    {r.rule}
                    {!weighted && <> · off (weight 0)</>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="muted small" style={{ marginTop: 8 }}>
        Score is the weighted share of rules passed, scaled to 100. Set weight 0
        to keep a metric out of the score. Changes apply to the next composition.
      </p>
    </Section>
  );
}
