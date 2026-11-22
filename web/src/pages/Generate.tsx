import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api, fmt } from "../api";
import {
  Badge, DaysPicker, ErrorBox, Field, Icon, Loading, Num, PageHeader, RangeRow,
  ReplaceBanks, Section, Seg, Tabs, Toggle,
} from "../components";
import { AcceptancePanel } from "./Acceptance";
import { IndicatorsPanel } from "./Indicators";
import type { RunRequest } from "../api-types";
import type { Config, IndicatorDef, Policy, RunInfo, SymbolInfo, Trailing } from "../types";

const TFS = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];
type Tab = "setup" | "execution" | "rules" | "acceptance" | "indicators";

function PolicyEditor({ title, subtitle, policy, onChange }: {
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

export function GeneratePage({ config, setConfig, catalogue, symbols, refresh, onStarted, go }: {
  config: Config; setConfig: (c: Config) => void; catalogue: IndicatorDef[];
  symbols: SymbolInfo[]; refresh: () => Promise<void>;
  onStarted: (id: string) => void; go: (p: string) => void;
}) {
  const [tab, setTab] = useState<Tab>("setup");
  const [error, setError] = useState<string | null>(null);
  const [pre, setPre] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [buildingTf, setBuildingTf] = useState(false);
  const [replaceBanks, setReplaceBanks] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [active, setActive] = useState<RunInfo | null>(null);
  const [profiles, setProfiles] = useState<{ name: string; config: Config }[]>(() => {
    try { return JSON.parse(localStorage.getItem("sqx.profiles") || "[]"); } catch { return []; }
  });

  const split = config.split ?? {
    purge_days: 2, oos_report_only: true,
    quick_checks: { enabled: true, start_bar: true, start_bar_offsets: 2, start_bar_min_shift_pct: 10,
      max_sharpe_drop_pct: 40, cost_multiplier: 2, cost_max_sharpe_drop_pct: 50,
      skip_trade_pct: 0.1, skip_max_net_drop_pct: 50 },
  };

  const upd = useCallback((fn: (c: Config) => void) => {
    const c = structuredClone(config); fn(c); setConfig(c);
  }, [config, setConfig]);

  function persistProfiles(next: { name: string; config: Config }[]) {
    setProfiles(next);
    try { localStorage.setItem("sqx.profiles", JSON.stringify(next)); } catch {}
  }
  function saveProfile() {
    const name = window.prompt("Profile name");
    if (!name) return;
    persistProfiles([...profiles.filter((p) => p.name !== name), { name, config: structuredClone(config) }]);
  }
  function applyPreset(name: "conservative" | "balanced" | "aggressive") {
    upd((c) => {
      const targets = { conservative: [25, 30], balanced: [50, 20], aggressive: [100, 10] } as const;
      const [target, isTrades] = targets[name];
      c.target_accepted = target;
      c.acceptance.is_gates.min_trades = isTrades;
    });
  }

  useEffect(() => {
    let alive = true;
    async function probe() {
      try {
        const run = await api.get<RunInfo | null>("/api/runs/active");
        if (alive) setActive(run);
      } catch {}
    }
    probe();
    const timer = setInterval(probe, 3000);
    return () => { alive = false; clearInterval(timer); };
  }, []);

  const missingTf = useMemo(() => {
    if (config.timeframe === "M1") return [];
    return config.symbols.filter((sym) => {
      const info = symbols.find((s) => s.symbol === sym);
      return info && !(info.bar_caches || []).some((b) => b.timeframe === config.timeframe);
    });
  }, [config.symbols, config.timeframe, symbols]);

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

  async function check() {
    setBusy(true); setError(null);
    try {
      const p = await api.post<any>("/api/preflight", config);
      setPre(p);
      setConfirming(p.ok);
      if (!p.ok) setError(p.errors.join(" · "));
    } catch (e) { setError(String(e)); }
    setBusy(false);
  }

  async function start() {
    setBusy(true); setError(null);
    try {
      const p = pre?.ok ? pre : await api.post<any>("/api/preflight", config);
      setPre(p);
      if (!p.ok) { setError(p.errors.join(" · ")); setBusy(false); return; }
      const body: RunRequest = { config, clear_banks: replaceBanks };
      const r = await api.post<{ run_id: string }, RunRequest>("/api/runs", body);
      setConfirming(false);
      onStarted(r.run_id);
    } catch (e) { setError(String(e)); }
    setBusy(false);
  }

  const enabled = catalogue.filter((i) => config.indicators[i.id]?.enabled).length;

  if (active) {
    const acc = active.stats?.accepted ?? active.accepted ?? 0;
    const target = active.stats?.target ?? active.target ?? config.target_accepted;
    const pct = target ? Math.min(100, (acc / target) * 100) : 0;
    const funnel = active.funnel ?? active.stats?.funnel ?? {};
    const live = ["running", "queued", "stopping"].includes(active.status);
    return (
      <div className="page">
        <PageHeader title="Generate" description="A generation is running. Only one can run at a time."
          actions={<button className="btn" onClick={() => onStarted(active.run_id)}>Open in Runs</button>} />
        <ErrorBox error={error} />
        <Section title={`Run ${active.run_id}`} subtitle={`${active.name || "Strategy generation"} · ${active.status}`}
          right={live && (
            <button className="btn danger" onClick={async () => {
              try { await api.post(`/api/runs/${active.run_id}/stop`); } catch (e) { setError(String(e)); }
            }}>Stop</button>
          )}>
          <div className="progress"><div style={{ width: `${pct}%` }} /></div>
          <div className="run-sub">
            <span>{fmt(acc, 0)} / {fmt(target, 0)} accepted</span>
            <span>{fmt(active.attempts ?? 0, 0)} tested</span>
            <span>{fmt(active.throughput ?? 0, 2)}/s</span>
          </div>
          <div className="split-rail-legend" style={{ marginTop: 14 }}>
            <span>Failed in-sample <b>{fmt(funnel.is_fail ?? 0, 0)}</b></span>
            <span>Ratios <b>{fmt(funnel.ratio_fail ?? 0, 0)}</b></span>
            <span>Cross-checks <b>{fmt(funnel.quick_fail ?? 0, 0)}</b></span>
          </div>
        </Section>
      </div>
    );
  }

  return (
    <div className="page">
      <PageHeader title="Generate" description="What the search samples, how fills are simulated, and what a strategy must survive before it is kept."
        actions={<button className="btn primary" onClick={check} disabled={busy}>
          {busy ? "Checking…" : "Check and start"}
        </button>} />

      <div className="profile-bar">
        <select value="" onChange={(e) => {
          const p = profiles.find((x) => x.name === e.target.value);
          if (p) setConfig(structuredClone(p.config));
        }}>
          <option value="">Load profile…</option>
          {profiles.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}
        </select>
        <button className="btn small" onClick={saveProfile}>Save profile</button>
        {profiles.length > 0 && (
          <button className="btn small icon" title="Delete a profile"
            aria-label="Delete a profile" onClick={() => {
            const name = window.prompt(`Delete which profile? ${profiles.map((p) => p.name).join(", ")}`);
            if (name) persistProfiles(profiles.filter((p) => p.name !== name));
          }}><Icon name="trash" size={14} /></button>
        )}
      </div>

      <Tabs<Tab> value={tab} onChange={setTab} tabs={[
        { id: "setup", label: "Setup" },
        { id: "execution", label: "Execution" },
        { id: "rules", label: "Rules" },
        { id: "acceptance", label: "Acceptance" },
        { id: "indicators", label: "Indicators", count: enabled },
      ]} />

      <ErrorBox error={error} />
      {message && <div className="ok-box">{message}</div>}
      {pre && (
        <div className={`preflight ${pre.ok ? "ok" : "bad"}`}>
          <div className="preflight-main">
            {pre.ok ? "Configuration ready" : "Fix the configuration first"}
            <span>{enabled} indicators · {pre.indicator_variants.toLocaleString()} variants · target {config.target_accepted}</span>
          </div>
          <div className="preflight-side">~{Math.max(1, Math.round((pre.rough_seconds || 0) / 60))} min</div>
          {pre.errors?.length > 0 && <ul>{pre.errors.map((e: string) => <li key={e}>{e}</li>)}</ul>}
          {pre.warnings?.length > 0 && <ul className="warn">{pre.warnings.map((e: string) => <li key={e}>{e}</li>)}</ul>}
          {pre.ok && (
            <div className="head-actions" style={{ gridColumn: "1 / -1" }}>
              <button className="btn primary" onClick={start} disabled={busy}>
                {busy ? "Starting…" : "Start generation"}
              </button>
              <ReplaceBanks group="initial_generation" value={replaceBanks}
                onChange={setReplaceBanks} />
              <span className="muted small">
                {config.symbols.join(", ")} · {config.timeframe} · target {config.target_accepted} accepted
              </span>
            </div>
          )}
        </div>
      )}

      {tab === "setup" && (
        <>
          <Section title="Markets" subtitle="Signals are computed on the selected timeframe; every fill is simulated on the M1 series.">
            <div className="form-grid">
              <Field label="Symbols" className="span-2"
                hint="Imported instruments only. Add or import data on the Data page.">
                <div className="chips">
                  {symbols.map((s) => (
                    <button key={s.symbol}
                      className={`chip ${config.symbols.includes(s.symbol) ? "active" : ""}`}
                      aria-pressed={config.symbols.includes(s.symbol)}
                      onClick={() => upd((c) => {
                        c.symbols = c.symbols.includes(s.symbol)
                          ? c.symbols.filter((x) => x !== s.symbol)
                          : [...c.symbols, s.symbol];
                      })}>{s.symbol}</button>
                  ))}
                  {symbols.length === 0 && <span className="muted">No instruments yet</span>}
                </div>
                <div style={{ marginTop: 8 }}>
                  <button className="btn tiny ghost" onClick={() => go("data")}>Manage data</button>
                </div>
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
              <Field label="Fills" hint="Only 1-minute OHLC modelling is supported.">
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

          <Section title="Search target" subtitle="The run loops until the target is reached or you stop it. There is no attempt cap.">
            <div className="form-grid">
              <Field label="Accepted target">
                <Num value={config.target_accepted} min={1} step={10}
                  onChange={(v) => upd((c) => { c.target_accepted = v; })} />
              </Field>
              <Field label="Random seed" hint="Same seed, config and data reproduce the accepted set.">
                <Num value={config.seed} onChange={(v) => upd((c) => { c.seed = v; })} />
              </Field>
              <Field label="Preset" className="span-2" hint="Sets the target and the minimum-trade gates.">
                <div className="preset-grid">
                  {(["conservative", "balanced", "aggressive"] as const).map((p) => (
                    <button key={p} className="preset-card" onClick={() => applyPreset(p)}>
                      <strong>{p[0].toUpperCase() + p.slice(1)}</strong>
                      <span className="muted small">{p === "conservative" ? "Few, strict" : p === "balanced" ? "Steady" : "Many, loose"}</span>
                    </button>
                  ))}
                </div>
              </Field>
            </div>
          </Section>

          <Section title="Holdout split" subtitle="History is split once by time: in-sample first, then the out-of-sample tail. Out-of-sample is reported, not used for selection.">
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
              <Field label="Out-of-sample gating" hint="Off keeps OOS report-only. On also enforces the OOS gates.">
                <Toggle value={!split.oos_report_only}
                  label={split.oos_report_only ? "Report only" : "Enforced"}
                  onChange={(v) => upd((c) => { c.split = { ...(c.split ?? split), oos_report_only: !v }; })} />
              </Field>
            </div>
          </Section>
        </>
      )}

      {tab === "execution" && (
        <>
          <Section title="Entry execution" subtitle="Market fills at the next M1 open. Limit and stop entries become pending orders at a sampled distance.">
            <div className="form-grid">
              <Field label="Order type" className="span-2"
                hint="One per run. Market fills at the next M1 open; limit and stop become pending orders.">
                <div className="chips">
                  {(["market", "limit", "stop"] as const).map((t) => (
                    <button key={t} className={`chip ${config.orders.types[0] === t ? "active" : ""}`}
                      aria-pressed={config.orders.types[0] === t}
                      onClick={() => upd((c) => { c.orders.types = [t]; })}>
                      {t === "market" ? "Market" : t === "limit" ? "Limit" : "Stop"}</button>
                  ))}
                </div>
              </Field>
              <Field label="Max simultaneous orders">
                <Num value={config.orders.max_orders} min={1} max={3}
                  onChange={(v) => upd((c) => { c.orders.max_orders = v; })} />
              </Field>
              {config.orders.types[0] !== "market" && (
                <>
                  <Field label="Distance">
                    <Seg value={config.orders.distance_type}
                      options={[{ value: "fixed", label: "Fixed pips" }, { value: "atr", label: "ATR" }]}
                      onChange={(v) => upd((c) => { c.orders.distance_type = v; })} />
                  </Field>
                  <Field label="Pending lifetime">
                    <span className="param-title">Bars</span>
                    <RangeRow min={config.orders.expiry_bars_min} max={config.orders.expiry_bars_max}
                      step={config.orders.expiry_bars_step}
                      onChange={(v) => upd((c) => {
                        c.orders.expiry_bars_min = v.min; c.orders.expiry_bars_max = v.max;
                        c.orders.expiry_bars_step = v.step;
                      })} />
                  </Field>
                  <Field label="Distance range" className="span-2">
                    {config.orders.distance_type === "fixed" ? (
                      <RangeRow min={config.orders.pips_min} max={config.orders.pips_max}
                        step={config.orders.pips_step}
                        onChange={(v) => upd((c) => {
                          c.orders.pips_min = v.min; c.orders.pips_max = v.max; c.orders.pips_step = v.step;
                        })} />
                    ) : (
                      <>
                        <span className="param-title">ATR period</span>
                        <RangeRow min={config.orders.atr_period_min} max={config.orders.atr_period_max}
                          step={config.orders.atr_period_step}
                          onChange={(v) => upd((c) => {
                            c.orders.atr_period_min = v.min; c.orders.atr_period_max = v.max;
                            c.orders.atr_period_step = v.step;
                          })} />
                        <span className="param-title">ATR multiple</span>
                        <RangeRow min={config.orders.atr_mult_min} max={config.orders.atr_mult_max}
                          step={config.orders.atr_mult_step}
                          onChange={(v) => upd((c) => {
                            c.orders.atr_mult_min = v.min; c.orders.atr_mult_max = v.max;
                            c.orders.atr_mult_step = v.step;
                          })} />
                      </>
                    )}
                  </Field>
                </>
              )}
            </div>
          </Section>

          <Section title="Account and costs" subtitle="Position sizing and the execution cost model.">
            <div className="form-grid">
              <Field label="Sizing">
                <Seg value={config.risk.sizing}
                  options={[{ value: "fixed_lot", label: "Fixed lot" }, { value: "risk_percent", label: "Risk %" }]}
                  onChange={(v) => upd((c) => { c.risk.sizing = v; })} />
              </Field>
              {config.risk.sizing === "fixed_lot" ? (
                <Field label="Lot size">
                  <Num value={config.risk.fixed_lot} step={0.01} min={0.01}
                    onChange={(v) => upd((c) => { c.risk.fixed_lot = v; })} />
                </Field>
              ) : (
                <Field label="Risk per trade">
                  <Num value={config.risk.risk_percent} step={0.1} min={0.01} suffix="%"
                    onChange={(v) => upd((c) => { c.risk.risk_percent = v; })} />
                </Field>
              )}
              <Field label="Initial balance">
                <Num value={config.risk.balance} step={1000} min={100}
                  onChange={(v) => upd((c) => { c.risk.balance = v; })} />
              </Field>
              <Field label="Leverage cap">
                <Num value={config.risk.leverage} min={1} suffix="x"
                  onChange={(v) => upd((c) => { c.risk.leverage = v; })} />
              </Field>
              <Field label="Spread" hint="Round-turn, in pips.">
                <Num value={config.risk.spread_pips} step={0.1} min={0} suffix="pips"
                  onChange={(v) => upd((c) => { c.risk.spread_pips = v; })} />
              </Field>
              <Field label="Slippage">
                <Num value={config.risk.slippage_pips} step={0.1} min={0} suffix="pips"
                  onChange={(v) => upd((c) => { c.risk.slippage_pips = v; })} />
              </Field>
              <Field label="Commission">
                <Num value={config.risk.commission_per_lot} step={1} min={0} suffix="/lot"
                  onChange={(v) => upd((c) => { c.risk.commission_per_lot = v; })} />
              </Field>
            </div>
          </Section>

          <Section title="Session" subtitle="No new entries outside the window; open trades close at the end hour.">
            <div className="form-grid">
              <Field label="Start hour (UTC)">
                <Num value={config.session.start_hour} min={0} max={23}
                  onChange={(v) => upd((c) => { c.session.start_hour = v; })} />
              </Field>
              <Field label="End hour (UTC)">
                <Num value={config.session.end_hour} min={0} max={23}
                  onChange={(v) => upd((c) => { c.session.end_hour = v; })} />
              </Field>
              <Field label="Close at end">
                <Toggle value={config.session.close_at_end}
                  onChange={(v) => upd((c) => { c.session.close_at_end = v; })} label="Force close" />
              </Field>
              <Field label="Days traded" className="span-2">
                <DaysPicker days={config.session.days} onChange={(d) => upd((c) => { c.session.days = d; })} />
              </Field>
            </div>
          </Section>
        </>
      )}

      {tab === "rules" && (
        <>
          <Section title="Rule shape" subtitle="How many conditions a strategy may use and how positions exit.">
            <div className="form-grid">
              <Field label="Max entry indicators">
                <Num value={config.max_entry_indicators} min={1} max={6}
                  onChange={(v) => upd((c) => { c.max_entry_indicators = v; })} />
              </Field>
              <Field label="Max exit indicators">
                <Num value={config.max_exit_indicators} min={0} max={6}
                  onChange={(v) => upd((c) => { c.max_exit_indicators = v; })} />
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
      )}

      {tab === "acceptance" && <AcceptancePanel config={config} setConfig={setConfig} />}
      {tab === "indicators" && <IndicatorsPanel config={config} setConfig={setConfig} catalogue={catalogue} />}

      {busy && <Loading what="Checking configuration" />}
    </div>
  );
}
