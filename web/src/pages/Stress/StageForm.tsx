import React from "react";
import { Num, Seg, Toggle } from "../../components";
import type { StressConfig } from "../../types";

type PatchStage = (stage: keyof StressConfig, key: string,
  value: number | boolean | string | string[] | null) => void;

/* The stage configuration cards: the five pipeline stages, then the optional
   retest/manipulation stages, which are off by default. */
export function StageForm({ config, patchStage }: {
  config: StressConfig; patchStage: PatchStage;
}) {
  return (
    <>
      <div className="two-col" style={{ marginTop: 20 }}>
        <article className="section inner">
          <div className="section-head">
            <div><h2>1 · Parameter sensitivity</h2>
              <p className="muted">Perturb optimised parameters by ±10–20%.</p></div>
            <Toggle value={config.parameter.enabled}
              onChange={(v) => patchStage("parameter", "enabled", v)} />
          </div>
          <div className="form-grid">
            <label className="field"><span className="field-label">Rounds</span>
              <Num value={config.parameter.rounds} min={15} max={50} step={1}
                onChange={(v) => patchStage("parameter", "rounds", v)} /></label>
            <label className="field"><span className="field-label">Perturb min</span>
              <Num value={config.parameter.perturb_min_pct} min={0} max={100} step={1}
                suffix="% ±" onChange={(v) => patchStage("parameter", "perturb_min_pct", v)} /></label>
            <label className="field"><span className="field-label">Perturb max</span>
              <Num value={config.parameter.perturb_max_pct} min={0} max={100} step={1}
                suffix="% ±" onChange={(v) => patchStage("parameter", "perturb_max_pct", v)} /></label>
            <label className="field"><span className="field-label">Max Sharpe drop</span>
              <Num value={config.parameter.max_sharpe_drop_pct} min={0} max={100} step={1}
                suffix="%" onChange={(v) => patchStage("parameter", "max_sharpe_drop_pct", v)} /></label>
            <label className="field"><span className="field-label">Max PF drop</span>
              <Num value={config.parameter.max_profit_factor_drop_pct} min={0} max={100} step={1}
                suffix="%" onChange={(v) => patchStage("parameter", "max_profit_factor_drop_pct", v)} /></label>
            <label className="field"><span className="field-label">Profitable variants</span>
              <Num value={config.parameter.min_profitable_pct} min={0} max={100} step={1}
                suffix="%" onChange={(v) => patchStage("parameter", "min_profitable_pct", v)} /></label>
          </div>
        </article>

        <article className="section inner">
          <div className="section-head">
            <div><h2>2 · Price &amp; cost sensitivity</h2>
              <p className="muted">Gaussian H/L/C noise plus 2–3× slippage and commission.</p></div>
            <Toggle value={config.price_cost.enabled}
              onChange={(v) => patchStage("price_cost", "enabled", v)} />
          </div>
          <div className="form-grid">
            <label className="field"><span className="field-label">Rounds</span>
              <Num value={config.price_cost.rounds} min={1} max={50} step={1}
                onChange={(v) => patchStage("price_cost", "rounds", v)} /></label>
            <label className="field"><span className="field-label">Noise min</span>
              <Num value={config.price_cost.noise_min_pct} min={0} max={5} step={0.01}
                suffix="% σ" onChange={(v) => patchStage("price_cost", "noise_min_pct", v)} /></label>
            <label className="field"><span className="field-label">Noise max</span>
              <Num value={config.price_cost.noise_max_pct} min={0} max={5} step={0.01}
                suffix="% σ" onChange={(v) => patchStage("price_cost", "noise_max_pct", v)} /></label>
            <label className="field"><span className="field-label">Max Sharpe drop</span>
              <Num value={config.price_cost.max_sharpe_drop_pct} min={0} max={100} step={1}
                suffix="%" onChange={(v) => patchStage("price_cost", "max_sharpe_drop_pct", v)} /></label>
            <label className="field"><span className="field-label">Cost multiplier min</span>
              <Num value={config.price_cost.cost_multiplier_min} min={1} max={10} step={0.1}
                suffix="×" onChange={(v) => patchStage("price_cost", "cost_multiplier_min", v)} /></label>
            <label className="field"><span className="field-label">Cost multiplier max</span>
              <Num value={config.price_cost.cost_multiplier_max} min={1} max={10} step={0.1}
                suffix="×" onChange={(v) => patchStage("price_cost", "cost_multiplier_max", v)} /></label>
            <label className="field"><span className="field-label">Cost-stress profitable</span>
              <Num value={config.price_cost.min_profitable_pct} min={0} max={100} step={1}
                suffix="%" onChange={(v) => patchStage("price_cost", "min_profitable_pct", v)} /></label>
            <label className="field"><span className="field-label">Baseline slippage</span>
              <Num value={config.price_cost.baseline_slippage_pips ?? 0} min={0} step={0.1}
                suffix="pips" onChange={(v) => patchStage("price_cost", "baseline_slippage_pips", v)} />
              <span className="hint">0 uses the strategy; if both costs are zero a small stress floor is applied.</span></label>
            <label className="field"><span className="field-label">Baseline commission</span>
              <Num value={config.price_cost.baseline_commission_per_lot ?? 0} min={0} step={0.5}
                suffix="per lot" onChange={(v) => patchStage("price_cost", "baseline_commission_per_lot", v)} /></label>
          </div>
        </article>

        <article className="section inner">
          <div className="section-head">
            <div><h2>3 · Trade shuffling</h2>
              <p className="muted">Reshuffle the trade return vector and measure the drawdown distribution.</p></div>
            <Toggle value={config.shuffle.enabled}
              onChange={(v) => patchStage("shuffle", "enabled", v)} />
          </div>
          <div className="form-grid">
            <label className="field"><span className="field-label">Rounds</span>
              <Num value={config.shuffle.rounds} min={1000} max={5000} step={100}
                onChange={(v) => patchStage("shuffle", "rounds", v)} /></label>
            <label className="field"><span className="field-label">p95 MaxDD multiple</span>
              <Num value={config.shuffle.p95_max_dd_multiple} min={1} max={10} step={0.1}
                suffix="×" onChange={(v) => patchStage("shuffle", "p95_max_dd_multiple", v)} /></label>
            <label className="field"><span className="field-label">p99 MaxDD multiple</span>
              <Num value={config.shuffle.p99_max_dd_multiple} min={1} max={10} step={0.1}
                suffix="×" onChange={(v) => patchStage("shuffle", "p99_max_dd_multiple", v)} /></label>
          </div>
        </article>

        <article className="section inner">
          <div className="section-head">
            <div><h2>4 · Monte Carlo price permutation</h2>
              <p className="muted">Block-bootstrap or GARCH synthetic M1 price paths.</p></div>
            <Toggle value={config.monte_carlo.enabled}
              onChange={(v) => patchStage("monte_carlo", "enabled", v)} />
          </div>
          <div className="form-grid">
            <label className="field"><span className="field-label">Rounds</span>
              <Num value={config.monte_carlo.rounds} min={500} max={1000} step={50}
                onChange={(v) => patchStage("monte_carlo", "rounds", v)} /></label>
            <label className="field"><span className="field-label">Method</span>
              <Seg value={config.monte_carlo.method}
                options={[{ value: "block_bootstrap", label: "Block bootstrap" },
                  { value: "garch", label: "GARCH(1,1)" }]}
                onChange={(v) => patchStage("monte_carlo", "method", v)} /></label>
            <label className="field"><span className="field-label">Block size</span>
              <Num value={config.monte_carlo.block_size} min={10} max={5000} step={10}
                suffix="bars" onChange={(v) => patchStage("monte_carlo", "block_size", v)} /></label>
            <label className="field"><span className="field-label">Profitable paths</span>
              <Num value={config.monte_carlo.min_profitable_pct} min={0} max={100} step={1}
                suffix="%" onChange={(v) => patchStage("monte_carlo", "min_profitable_pct", v)} /></label>
          </div>
        </article>

        <article className="section inner span-2">
          <div className="section-head">
            <div><h2>5 · Cross-market validation</h2>
              <p className="muted">Run the unchanged rules on alternate instruments.</p></div>
            <Toggle value={config.cross_market.enabled}
              onChange={(v) => patchStage("cross_market", "enabled", v)} />
          </div>
          <div className="form-grid">
            <label className="field span-2"><span className="field-label">Alternate symbols</span>
              <input value={(config.cross_market.alternate_symbols || []).join(", ")}
                placeholder="EURUSD, GBPUSD"
                onChange={(e) => patchStage("cross_market", "alternate_symbols",
                  e.target.value.split(",").map((s) => s.trim()).filter(Boolean))} />
              <span className="hint">Leave empty to use every other imported symbol with the same timeframe.</span>
            </label>
            <label className="field"><span className="field-label">Minimum average PF</span>
              <Num value={config.cross_market.min_avg_profit_factor} min={0} step={0.05}
                onChange={(v) => patchStage("cross_market", "min_avg_profit_factor", v)} /></label>
          </div>
        </article>
      </div>

      <div className="recap">
        <div className="section-head" style={{ marginBottom: 12 }}>
          <div><h2>Retest and manipulation</h2>
            <p className="muted">Off by default. Each is the StrategyQuant cross-check of the same name.</p></div>
        </div>
        <div className="form-grid">
          {([
            ["skip_trades", "Skip trades", ["rounds", "skip_pct", "min_profitable_pct"]],
            ["block_randomize", "Block randomization", ["rounds", "block_size", "p95_max_dd_multiple"]],
            ["degrade_execution", "Degrade execution", ["rounds", "degrade_min_pct", "degrade_max_pct"]],
            ["start_bar", "Random start bar", ["rounds", "max_sharpe_drop_pct", "min_profitable_pct"]],
            ["spread_slippage", "Spread and slippage", ["rounds", "spread_multiplier_max", "slippage_multiplier_max"]],
          ] as const).map(([key, label, fields]) => {
            const stage = (config as any)[key];
            if (!stage) return null;
            return (
              <article className="section inner" key={key}>
                <div className="section-head">
                  <div><h2>{label}</h2></div>
                  <Toggle value={stage.enabled}
                    onChange={(v) => patchStage(key as keyof StressConfig, "enabled", v)} />
                </div>
                <div className="form-grid">
                  {fields.map((f) => (
                    <label className="field" key={f}>
                      <span className="field-label">{f.replace(/_/g, " ")}</span>
                      <Num value={stage[f] ?? 0}
                        onChange={(v) => patchStage(key as keyof StressConfig, f, v)} />
                    </label>
                  ))}
                </div>
              </article>
            );
          })}
        </div>
      </div>
    </>
  );
}
