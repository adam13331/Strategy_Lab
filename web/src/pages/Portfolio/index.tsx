import React, { useEffect, useState } from "react";
import { api, fmt } from "../../api";
import { Badge, ErrorBox, Field, Num, Section } from "../../components";
import { Constraints } from "./Constraints";
import { PermanentStrategies, type PermanentStrategy } from "./Mt5Strategies";
import { ProfileSection, type RuleCfg } from "./ProfileSection";
import { PortfolioResults } from "./Results";
import type { Composed, Portfolio, ProfileDef, PropRules } from "./types";

type ComposeBody = {
  strategy_ids: string[];
  max_corr: number;
  vol_target: number;
  min_strategies: number;
  max_strategies: number;
  profile_rules: Record<string, RuleCfg>;
  weights?: Record<string, number>;
  exposure: number;
  prop_rules: PropRules;
  shuffle_rounds: number;
};

function rulesFromProfile(p: ProfileDef): Record<string, RuleCfg> {
  const out: Record<string, RuleCfg> = {};
  for (const r of p.rules) {
    out[r.key] = { op: r.op, threshold: r.threshold, weight: r.weight };
  }
  return out;
}

const DEFAULT_PROP: PropRules = {
  profit_target_pct: 10,
  max_daily_loss_pct: 5,
  max_total_loss_pct: 10,
  min_trading_days: 0,
  max_days: 30,
  rounds: 1000,
};

/* The portfolio page container: archived strategies, the profile and
   constraint panels, prop-firm rules, compose and result export. */
export function PortfolioPage() {
  const [rows, setRows] = useState<PermanentStrategy[]>([]);
  const [rowsLoading, setRowsLoading] = useState(true);
  const [selected, setSelected] = useState<string[]>([]);
  const [weights, setWeights] = useState<Record<string, number>>({});
  const [weightsTouched, setWeightsTouched] = useState(false);
  const [exposure, setExposure] = useState(1);

  const [profile, setProfile] = useState<ProfileDef | null>(null);
  const [rules, setRules] = useState<Record<string, RuleCfg>>({});
  const [maxCorr, setMaxCorr] = useState(0.5);
  const [minStrategies, setMinStrategies] = useState(1);
  const [maxStrategies, setMaxStrategies] = useState(12);
  const [propRules, setPropRules] = useState<PropRules>(DEFAULT_PROP);
  const [shuffleRounds, setShuffleRounds] = useState(2000);
  const [composing, setComposing] = useState(false);
  const [result, setResult] = useState<Composed | null>(null);
  const [exporting, setExporting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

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

  useEffect(() => {
    loadStrategies();
    api.get<ProfileDef[]>("/api/portfolio/profiles")
      .then((list) => {
        const p = list[0] || null;
        setProfile(p);
        setRules(p ? rulesFromProfile(p) : {});
      })
      .catch((e) => setError(String(e)));
  }, []);

  function toggle(id: string) {
    setSelected((cur) => {
      if (cur.includes(id)) return cur.filter((x) => x !== id);
      return [...cur, id];
    });
    setWeights((w) => (w[id] === undefined ? { ...w, [id]: 1 } : w));
  }

  function setWeight(id: string, value: number) {
    setWeights((w) => ({ ...w, [id]: Number.isFinite(value) ? Math.max(0, value) : 0 }));
    setWeightsTouched(true);
  }

  function setProp(patch: Partial<PropRules>) {
    setPropRules((p) => ({ ...p, ...patch }));
  }

  async function compose() {
    if (!selected.length) { setError("Select at least one strategy"); return; }
    setComposing(true); setError(null); setResult(null);
    try {
      const body: ComposeBody = {
        strategy_ids: selected,
        max_corr: maxCorr,
        vol_target: 0.12,
        min_strategies: minStrategies,
        max_strategies: maxStrategies,
        profile_rules: rules,
        exposure,
        prop_rules: propRules,
        shuffle_rounds: shuffleRounds,
      };
      if (weightsTouched) {
        body.weights = Object.fromEntries(
          selected.map((id) => [id, weights[id] ?? 1]));
      }
      const r = await api.post<Composed, ComposeBody>(
        "/api/portfolio/compose-permanent", body);
      setResult(r);
    } catch (e) { setError(String(e)); }
    setComposing(false);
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
      const a = document.createElement("a");
      a.href = url;
      a.download = `SQX_portfolio_${p.id}.mq5`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) { setError(String(e)); }
    setExporting(null);
  }

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Portfolio Composer</h1>
          <p>
            Build low-correlation portfolios from strategies in permanent storage.
            Weights, trade-shuffle drawdown and a prop-firm pass rate are calculated
            before you export one single-symbol, multi-strategy Expert Advisor.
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

      <ProfileSection profile={profile} rules={rules} setRules={setRules}
        onReset={() => setRules(profile ? rulesFromProfile(profile) : {})} />

      <PermanentStrategies rows={rows} loading={rowsLoading} selected={selected}
        onToggle={toggle}
        onSelectAll={() => {
          setSelected(rows.map((r) => r.strategy_id));
          setWeights((w) => {
            const next = { ...w };
            for (const r of rows) if (next[r.strategy_id] === undefined) next[r.strategy_id] = 1;
            return next;
          });
        }}
        onClear={() => setSelected([])}
        weights={weights} onWeight={setWeight} />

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
          <Field label="Custom exposure"
            hint="Used when you edit strategy weights. 1.0 means normal sizing.">
            <Num value={exposure} min={0.01} max={2} step={0.05}
              onChange={setExposure} />
          </Field>
        </div>
      </Section>

      <Constraints maxCorr={maxCorr} setMaxCorr={setMaxCorr}
        minStrategies={minStrategies} setMinStrategies={setMinStrategies}
        maxStrategies={maxStrategies} setMaxStrategies={setMaxStrategies}
        composing={composing} canCompose={selected.length > 0}
        onCompose={() => { compose(); }} />

      {result && (
        <PortfolioResults result={result}
          onExport={exportEa} exporting={exporting} />
      )}
    </div>
  );
}
