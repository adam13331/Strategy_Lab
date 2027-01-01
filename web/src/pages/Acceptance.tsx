import React from "react";
import { Field, Num, Section, Toggle } from "../components";
import type { Config, Diversification, Gates, QuickChecks, SplitPlan } from "../types";
import type { RobustnessGate } from "../api-types";

const ROWS: { key: keyof Gates; label: string; hint: string; step: number }[] = [
  { key: "min_trades", label: "Minimum trades", hint: "Closed trades in the segment", step: 1 },
  { key: "min_sharpe", label: "Minimum Sharpe", hint: "Annualised from daily equity returns, rf = 0", step: 0.05 },
  { key: "min_return_dd", label: "Minimum return / max DD", hint: "Net return divided by max drawdown", step: 0.05 },
  { key: "max_stagnation_days", label: "Maximum stagnation", hint: "Calendar days without a new equity high", step: 30 },
  { key: "max_drawdown_pct", label: "Maximum drawdown", hint: "Percent · 100 disables the gate", step: 5 },
  { key: "min_profit_factor", label: "Minimum profit factor", hint: "Gross wins divided by gross losses · 0 disables", step: 0.05 },
  { key: "min_win_rate", label: "Minimum win rate", hint: "Percent · 0 disables", step: 1 },
];

const DEFAULT_SPLIT: SplitPlan = {
  purge_days: 2,
  quick_checks: {
    enabled: true, start_bar: true, start_bar_offsets: 2, start_bar_min_shift_pct: 10,
    max_sharpe_drop_pct: 40, cost_multiplier: 2, cost_max_sharpe_drop_pct: 50,
    skip_trade_pct: 0.1, skip_max_net_drop_pct: 50,
  },
};

const DEFAULT_QC: QuickChecks = DEFAULT_SPLIT.quick_checks;

const DEFAULT_DIV: Diversification = {
  enabled: true, max_correlation: 0.90, min_trades: 20,
  near_duplicate: true, family_cap: 0, family_cap_pct: 0,
};
const DEFAULT_ROB: RobustnessGate = {
  enabled: true, overfitting: true, min_deflated_sharpe: 0.5,
  max_pbo: 0.5, max_reality_check_p: 0.1, rc_bootstrap: 100,
  rolling_window: 40, rolling_min_candidates: 20,
};

function GateEditor({ title, subtitle, gates, onChange }: {
  title: string; subtitle: string; gates: Gates; onChange: (g: Gates) => void;
}) {
  return (
    <Section title={title} subtitle={subtitle}>
      <div className="gate-editor">
        {ROWS.map((r) => (
          <div className="gate-row" key={r.key}>
            <div>
              <span className="field-label">{r.label}</span>
              <span className="hint">{r.hint}</span>
            </div>
            <Num value={gates[r.key]} step={r.step}
              onChange={(v) => onChange({ ...gates, [r.key]: v })} />
          </div>
        ))}
      </div>
    </Section>
  );
}

export function AcceptancePanel({ config, setConfig }: {
  config: Config; setConfig: (c: Config) => void;
}) {
  const split = config.split ?? DEFAULT_SPLIT;
  const qc: QuickChecks = split.quick_checks ?? DEFAULT_QC;
  const rob: RobustnessGate = (config.acceptance?.robustness ?? DEFAULT_ROB) as RobustnessGate;
  const upd = (fn: (c: Config) => void) => {
    const c = structuredClone(config); fn(c); setConfig(c);
  };
  const setSplit = (patch: Partial<SplitPlan>) => upd((c) => {
    c.split = { ...(c.split ?? DEFAULT_SPLIT), ...patch };
  });
  const div: Diversification = config.acceptance?.diversification ?? DEFAULT_DIV;
  const setDiv = (patch: Partial<Diversification>) => upd((c) => {
    c.acceptance.diversification = {
      ...(c.acceptance.diversification ?? DEFAULT_DIV), ...patch };
  });
  const setQc = (patch: Partial<QuickChecks>) => upd((c) => {
    const base = c.split ?? DEFAULT_SPLIT;
    c.split = { ...base, quick_checks: { ...(base.quick_checks ?? DEFAULT_QC), ...patch } };
  });
  const setRob = (patch: Partial<RobustnessGate>) => upd((c) => {
    c.acceptance.robustness = {
      ...(c.acceptance.robustness ?? DEFAULT_ROB), ...patch };
  });

  return (
    <>
      <div className="note-box">
        A strategy must clear the in-sample gates and the out-of-sample gates before it is stored in the bank.
        Ratios compare OOS to IS, so decay is visible too.
      </div>

      <Section title="Split" subtitle="History is split once by time per instrument: in-sample first, then the untouched OOS tail.">
        <div className="form-grid">
          <Field label="Out-of-sample share">
            <div className="slider-row">
              <input type="range" min={10} max={60} step={5} value={config.oos_pct}
                onChange={(e) => upd((c) => { c.oos_pct = Number(e.target.value); })} />
              <Num value={config.oos_pct} min={10} max={60} step={5} suffix="%"
                onChange={(v) => upd((c) => { c.oos_pct = v; })} />
            </div>
          </Field>
          <Field label="No-trade gap" hint="Days without entries before the OOS boundary.">
            <Num value={split.purge_days} min={0} max={30} step={1} suffix="d"
              onChange={(v) => setSplit({ purge_days: v })} />
          </Field>
        </div>
      </Section>

      <GateEditor title="In-sample gates" subtitle="Every candidate must clear these to be kept."
        gates={config.acceptance.is_gates}
        onChange={(g) => upd((c) => { c.acceptance.is_gates = g; })} />

      <GateEditor title="Out-of-sample gates" subtitle="Every candidate must clear these too before it is kept."
        gates={config.acceptance.oos_gates}
        onChange={(g) => upd((c) => { c.acceptance.oos_gates = g; })} />

      <Section title="Decay ratios" subtitle="OOS value divided by IS value. 0 disables a check; 1 asks for full retention.">
        <div className="form-grid">
          {([
            ["min_oos_is_net_return", "Net return"],
            ["min_oos_is_sharpe", "Sharpe"],
            ["min_oos_is_return_dd", "Return / max DD"],
            ["min_oos_is_profit_factor", "Profit factor"],
          ] as const).map(([key, label]) => (
            <Field key={key} label={label}>
              <Num value={config.acceptance[key] ?? 0} min={0} max={4} step={0.05}
                onChange={(v) => upd((c) => { c.acceptance[key] = v; })} />
            </Field>
          ))}
          <Field label="Two OOS windows"
            hint="Split the out-of-sample curve into two equal time halves. Both halves must keep the minimum return.">
            <Toggle value={config.acceptance.two_oos_windows ?? true}
              onChange={(v) => upd((c) => { c.acceptance.two_oos_windows = v; })}
              label={(config.acceptance.two_oos_windows ?? true) ? "On" : "Off"} />
          </Field>
          <Field label="Min return per OOS half" hint="Percent return each OOS half must reach. 0 requires both halves to stay positive.">
            <Num value={config.acceptance.min_oos_half_return ?? 0} min={-10} max={50} step={0.5} suffix="%"
              onChange={(v) => upd((c) => { c.acceptance.min_oos_half_return = v; })} />
          </Field>
        </div>
      </Section>

      <Section title="Diversification"
        subtitle="A candidate that passed every gate still has to be more than another copy of what the bank holds."
        right={<Toggle value={div.enabled}
          onChange={(v) => setDiv({ enabled: v })}
          label={div.enabled ? "On" : "Off"} />}>
        <div className="form-grid">
          <Field label="Max correlation"
            hint="|Pearson| of in-sample daily returns against the accepted set.">
            <Num value={div.max_correlation} min={0} max={1} step={0.05}
              onChange={(v) => setDiv({ max_correlation: v })} />
          </Field>
          <Field label="Correlation min trades"
            hint="Shorter histories are too noisy to compare.">
            <Num value={div.min_trades} min={0} max={500} step={5}
              onChange={(v) => setDiv({ min_trades: v })} />
          </Field>
          <Field label="Near duplicates"
            hint="Same rules with neighbouring parameters count as one.">
            <Toggle value={div.near_duplicate}
              onChange={(v) => setDiv({ near_duplicate: v })}
              label={div.near_duplicate ? "Rejected" : "Allowed"} />
          </Field>
          <Field label="Family cap"
            hint="Maximum accepted strategies per rule family; 0 disables.">
            <Num value={div.family_cap} min={0} max={1000} step={1}
              onChange={(v) => setDiv({ family_cap: v })} />
          </Field>
          <Field label="Family cap share"
            hint="Same cap as a share of the accepted target; used when the absolute cap is 0.">
            <Num value={div.family_cap_pct} min={0} max={100} step={1} suffix="%"
              onChange={(v) => setDiv({ family_cap_pct: v })} />
          </Field>
        </div>
        <div className="note-box" style={{ marginTop: 12 }}>
          Families group the same indicator set and exit policy regardless of parameter values.
          The correlation gate clusters accepted strategies by their in-sample returns, so two different
          rule sets that trade the same way are treated as one. Rejected candidates are counted under
          "diversity" in the run funnel.
        </div>
      </Section>

      <Section title="Cross-checks" subtitle="Cheap filters run only on candidates that already passed the gates."
        right={<Toggle value={qc.enabled} onChange={(v) => setQc({ enabled: v })} label={qc.enabled ? "On" : "Off"} />}>
        <div className="form-grid">
          <Field label="Starting bar" hint="Re-run from later bars and compare Sharpe.">
            <Toggle value={qc.start_bar} onChange={(v) => setQc({ start_bar: v })} label={qc.start_bar ? "On" : "Off"} />
          </Field>
          <Field label="Start offsets">
            <Num value={qc.start_bar_offsets} min={1} max={5}
              onChange={(v) => setQc({ start_bar_offsets: v })} />
          </Field>
          <Field label="Max Sharpe drop">
            <Num value={qc.max_sharpe_drop_pct} min={0} max={100} step={5} suffix="%"
              onChange={(v) => setQc({ max_sharpe_drop_pct: v })} />
          </Field>
          <Field label="Shift from start">
            <Num value={qc.start_bar_min_shift_pct} min={1} max={60} step={1} suffix="%"
              onChange={(v) => setQc({ start_bar_min_shift_pct: v })} />
          </Field>
          <Field label="Cost multiplier" hint="Spread, slippage and commission.">
            <Num value={qc.cost_multiplier} min={1} max={10} step={0.5} suffix="×"
              onChange={(v) => setQc({ cost_multiplier: v })} />
          </Field>
          <Field label="Max Sharpe drop">
            <Num value={qc.cost_max_sharpe_drop_pct} min={0} max={100} step={5} suffix="%"
              onChange={(v) => setQc({ cost_max_sharpe_drop_pct: v })} />
          </Field>
          <Field label="Trades skipped">
            <Num value={qc.skip_trade_pct} min={0} max={0.5} step={0.05}
              onChange={(v) => setQc({ skip_trade_pct: v })} />
          </Field>
          <Field label="Max net drop">
            <Num value={qc.skip_max_net_drop_pct} min={0} max={100} step={5} suffix="%"
              onChange={(v) => setQc({ skip_max_net_drop_pct: v })} />
          </Field>
        </div>
      </Section>

      <Section title="Robustness" subtitle="Statistical checks on the candidate family. Turn off to speed up generation."
        right={<Toggle value={rob.enabled ?? true} onChange={(v) => setRob({ enabled: v })}
          label={(rob.enabled ?? true) ? "On" : "Off"} />}>
        <div className="form-grid">
          <Field label="Overfitting" hint="Deflated Sharpe, PBO and Reality Check on recent candidates.">
            <Toggle value={rob.overfitting ?? true} onChange={(v) => setRob({ overfitting: v })}
              label={(rob.overfitting ?? true) ? "On" : "Off"} />
          </Field>
          <Field label="Min deflated Sharpe" hint="Probability the Sharpe survives trial count.">
            <Num value={rob.min_deflated_sharpe ?? 0.5} min={0} max={1} step={0.05}
              onChange={(v) => setRob({ min_deflated_sharpe: v })} />
          </Field>
          <Field label="Max PBO" hint="Probability of backtest overfitting.">
            <Num value={rob.max_pbo ?? 0.5} min={0} max={1} step={0.05}
              onChange={(v) => setRob({ max_pbo: v })} />
          </Field>
          <Field label="Max Reality Check p" hint="White's Reality Check p-value.">
            <Num value={rob.max_reality_check_p ?? 0.1} min={0} max={1} step={0.05}
              onChange={(v) => setRob({ max_reality_check_p: v })} />
          </Field>
          <Field label="RC bootstrap rounds" hint="Lower is faster.">
            <Num value={rob.rc_bootstrap ?? 100} min={50} max={5000} step={50}
              onChange={(v) => setRob({ rc_bootstrap: v })} />
          </Field>
          <Field label="Rolling window" hint="Recent candidates kept for PBO / Reality Check.">
            <Num value={rob.rolling_window ?? 40} min={5} max={500} step={5}
              onChange={(v) => setRob({ rolling_window: v })} />
          </Field>
          <Field label="Rolling min candidates" hint="Candidates needed before rolling checks run.">
            <Num value={rob.rolling_min_candidates ?? 20} min={3} max={500} step={1}
              onChange={(v) => setRob({ rolling_min_candidates: v })} />
          </Field>
        </div>
      </Section>

      <Section title="Metric reference">
        <div className="metrics-doc">
          <div><h3>Trades</h3><p>Only closed trades count; a trade belongs to the segment where it opened.</p></div>
          <div><h3>Sharpe</h3><p>Mean over standard deviation of daily equity returns, times √252.</p></div>
          <div><h3>Return / DD</h3><p>Net return percent divided by maximum peak-to-trough drawdown percent.</p></div>
          <div><h3>Stagnation</h3><p>Calendar days between new equity highs, including the final open period.</p></div>
          <div><h3>Split</h3><p>Time ordered per instrument: the in-sample region, then the untouched OOS tail.</p></div>
          <div><h3>Costs</h3><p>Spread and slippage on both sides; commission per lot on entry and exit.</p></div>
        </div>
      </Section>
    </>
  );
}
