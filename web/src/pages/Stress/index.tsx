import React from "react";
import { api, fmt, pct } from "../../api";
import { Badge, ErrorBox, Num, ReplaceBanks, Section, Tabs } from "../../components";
import type { RunInfo, StressConfig, StressRun } from "../../types";
import { StressResults } from "./Results";
import { StressRunList } from "./RunList";
import { StageForm } from "./StageForm";
import { head } from "./shared";

type StressTab = "pipeline" | "runs" | "verdicts";

/* The stress page container: the tabbed views (pipeline form, run history,
   verdicts), live run state and the request that starts a pipeline. The stage
   form, run list and verdicts live in their own modules. */
export function StressPanel({ runs, goBanks, initialStrategyId, initialStrategyIds, onSendToMt5 }: {
  runs: RunInfo[]; goBanks?: (bankId?: string) => void;
  initialStrategyId?: string; initialStrategyIds?: string[];
  onSendToMt5?: (ids: string[]) => void;
}) {
  const withAccepted = runs.filter((r) => (r.stats?.accepted ?? 0) > 0);
  const initialSource = (withAccepted.find((r) => r.status === "completed")
    || withAccepted[0] || runs[0])?.run_id || "";
  const [sourceRunId, setSourceRunId] = React.useState(initialSource);
  const [config, setConfig] = React.useState<StressConfig | null>(null);
  const [stressRuns, setStressRuns] = React.useState<StressRun[]>([]);
  const [stressId, setStressId] = React.useState<string | undefined>(undefined);
  const [current, setCurrent] = React.useState<StressRun | null>(null);
  const [tab, setTab] = React.useState<StressTab>("pipeline");
  const [error, setError] = React.useState<string | null>(null);
  const [starting, setStarting] = React.useState(false);
  const [replaceBanks, setReplaceBanks] = React.useState(false);
  const [note, setNote] = React.useState<string | null>(null);
  // null means "every accepted strategy of the source run"; an array is an
  // explicit hand-picked selection, which the backend accepts across runs and
  // banks.
  const [picked, setPicked] = React.useState<string[] | null>(
    initialStrategyIds?.length ? initialStrategyIds
      : initialStrategyId ? [initialStrategyId] : null);
  const [query, setQuery] = React.useState("");
  const [runStrategies, setRunStrategies] = React.useState<
    { strategy_id: string; symbol: string; timeframe: string;
      score?: number; metrics_is?: any; metrics_oos?: any }[]>([]);
  const es = React.useRef<EventSource | null>(null);

  const refreshList = React.useCallback(async () => {
    try { setStressRuns(await api.get<StressRun[]>("/api/stress")); }
    catch (e) { setError(String(e)); }
  }, []);

  React.useEffect(() => { refreshList(); }, [refreshList]);

  React.useEffect(() => {
    if (!sourceRunId) { setConfig(null); return; }
    let alive = true;
    api.get<StressConfig>(`/api/stress/defaults?source_run_id=${encodeURIComponent(sourceRunId)}`)
      .then((c) => { if (alive) setConfig({ ...c, source_run_id: sourceRunId }); })
      .catch((e) => { if (alive) setError(String(e)); });
    return () => { alive = false; };
  }, [sourceRunId]);

  React.useEffect(() => {
    if (!stressId) { setCurrent(null); return; }
    let alive = true;
    es.current?.close();
    setCurrent(null);
    api.get<StressRun>(`/api/stress/${stressId}`)
      .then((r) => { if (alive) setCurrent(r); })
      .catch((e) => { if (alive) setError(String(e)); });
    const source = new EventSource(`/api/stress/${stressId}/events`);
    es.current = source;
    source.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        setCurrent((prev) => ({ ...(prev || {}), ...data } as StressRun));
        if (data.done) {
          source.close();
          refreshList();
          // The stream only carries the last few verdicts; the stored run is
          // what holds the full per-strategy result set, survivors included.
          api.get<StressRun>(`/api/stress/${stressId}`)
            .then((r) => { if (alive) setCurrent(r); })
            .catch(() => {});
        }
      } catch {}
    };
    source.onerror = () => source.close();
    return () => { alive = false; source.close(); };
  }, [stressId, refreshList]);

  React.useEffect(() => {
    if (!sourceRunId) { setRunStrategies([]); return; }
    let alive = true;
    api.get<{ items: { strategy_id: string; symbol: string; timeframe: string;
      score?: number; metrics_is?: any; metrics_oos?: any }[] }>(
      `/api/strategies?run_id=${encodeURIComponent(sourceRunId)}&limit=500`)
      .then((r) => { if (alive) setRunStrategies(r.items || []); })
      .catch(() => {});
    return () => { alive = false; };
  }, [sourceRunId]);

  // A strategy handed over from a run page or the library pins the selection to
  // itself and points the source run at the run it came from.
  React.useEffect(() => {
    if (!initialStrategyId) return;
    let alive = true;
    setPicked([initialStrategyId]);
    api.get<{ run_id?: string }>(`/api/strategies/${initialStrategyId}`)
      .then((rec) => { if (alive && rec?.run_id) setSourceRunId(rec.run_id); })
      .catch(() => {});
    return () => { alive = false; };
  }, [initialStrategyId]);

  const initialIdsKey = (initialStrategyIds || []).join("|");
  React.useEffect(() => {
    if (!initialStrategyIds?.length) return;
    let alive = true;
    setPicked(initialStrategyIds);
    setTab("pipeline");
    api.get<{ run_id?: string }>(`/api/strategies/${initialStrategyIds[0]}`)
      .then((rec) => { if (alive && rec?.run_id) setSourceRunId(rec.run_id); })
      .catch(() => {});
    return () => { alive = false; };
  }, [initialIdsKey]);

  const sourceRun = runs.find((r) => r.run_id === sourceRunId);
  const infoById = React.useMemo(() => {
    const m = new Map<string, typeof runStrategies[number]>();
    for (const s of runStrategies) m.set(s.strategy_id, s);
    return m;
  }, [runStrategies]);
  const options = React.useMemo(() => {
    const rows = new Map<string, string>();
    for (const s of runStrategies)
      rows.set(s.strategy_id, `${s.strategy_id} · ${s.symbol} ${s.timeframe}`);
    for (const id of picked || [])
      if (!rows.has(id)) rows.set(id, `${id} · picked`);
    return [...rows.entries()];
  }, [runStrategies, picked]);
  const strategies = picked === null
    ? (runStrategies.length || sourceRun?.stats?.accepted || sourceRun?.accepted || 0)
    : picked.length;
  const q = query.trim().toLowerCase();
  const shownOptions = q
    ? options.filter(([, label]) => label.toLowerCase().includes(q))
    : options;

  function togglePick(id: string) {
    setPicked((cur) => {
      const base = cur === null
        ? (runStrategies.length ? runStrategies.map((s) => s.strategy_id) : [id])
        : [...cur];
      return base.includes(id) ? base.filter((x) => x !== id) : [...base, id];
    });
  }

  const altCount = config?.cross_market.alternate_symbols?.length ?? 0;
  const perStrategy = config ? (
    (config.parameter.enabled ? config.parameter.rounds : 0)
    + (config.price_cost.enabled ? config.price_cost.rounds * 2 : 0)
    + (config.shuffle.enabled ? config.shuffle.rounds : 0)
    + (config.monte_carlo.enabled ? config.monte_carlo.rounds : 0)
    + (config.cross_market.enabled ? altCount : 0)
    + (config.skip_trades?.enabled ? config.skip_trades.rounds : 0)
    + (config.block_randomize?.enabled ? config.block_randomize.rounds : 0)
    + (config.degrade_execution?.enabled ? config.degrade_execution.rounds : 0)
    + (config.start_bar?.enabled ? config.start_bar.rounds : 0)
    + (config.spread_slippage?.enabled ? config.spread_slippage.rounds : 0)
  ) : 0;
  const totalTests = strategies * perStrategy;
  // Only enabled stages run, and only they count towards the run's stage total.
  const enabledStages = config ? [
    config.parameter, config.price_cost, config.shuffle, config.monte_carlo,
    config.cross_market, config.skip_trades, config.block_randomize,
    config.degrade_execution, config.start_bar, config.spread_slippage,
  ].filter((s) => s?.enabled).length : 0;

  function patch<K extends keyof StressConfig>(key: K, value: StressConfig[K]) {
    setConfig((c) => (c ? { ...c, [key]: value } : c));
  }
  function patchStage(stage: keyof StressConfig, key: string,
    value: number | boolean | string | string[] | null) {
    setConfig((c) => (c ? { ...c, [stage]: { ...(c[stage] as any), [key]: value } } : c));
  }

  async function start() {
    if (!config) return;
    setStarting(true); setError(null);
    try {
      const payload = picked && picked.length
        ? { ...config, strategy_ids: picked }
        : config;
      const r = await api.post<{ stress_id: string; deleted_banks?: number }>(
        "/api/stress",
        { config: payload, name: config.bank_name || undefined,
          clear_banks: replaceBanks });
      setStressId(r.stress_id);
      setTab("verdicts");
      if (r.deleted_banks) setNote(`Replaced ${r.deleted_banks} earlier bank(s).`);
      await refreshList();
    } catch (e) { setError(String(e)); }
    finally { setStarting(false); }
  }

  async function stop() {
    if (!stressId) return;
    try { await api.post(`/api/stress/${stressId}/stop`); }
    catch (e) { setError(String(e)); }
  }

  const live = !!current && ["queued", "running", "stopping"].includes(current.status);
  const doneCount = current?.strategies_done ?? 0;
  const totalCount = current?.strategies_total ?? 0;
  const progress = totalCount ? Math.min(100, (doneCount / totalCount) * 100) : 0;

  return (
    <>
      <ErrorBox error={error} />
      {note && <div className="ok-box">{note}</div>}

      {live && current && (
        <div className="live-bar">
          <Badge tone="accent">{current.status}</Badge>
          <span className="mono">{doneCount} / {totalCount} strategies</span>
          <span className="muted">{current.survivors ?? 0} survivors</span>
          <div className="progress" style={{ flex: 1, minWidth: 120 }}>
            <div style={{ width: `${progress}%` }} />
          </div>
          <button className="btn danger small" onClick={stop}>Stop</button>
        </div>
      )}

      <Tabs<StressTab> value={tab} onChange={setTab} tabs={[
        { id: "pipeline", label: "Pipeline" },
        { id: "runs", label: "Stress runs", count: stressRuns.length },
        { id: "verdicts", label: "Strategy verdicts" },
      ]} />

      {tab !== "runs" && (
        <div className="toolbar">
          <input className="search" placeholder="Search strategy id, symbol or timeframe"
            value={query} onChange={(e) => setQuery(e.target.value)} />
          {query && (
            <button className="btn tiny" onClick={() => setQuery("")}>Clear</button>
          )}
          <span className="muted small">{shownOptions.length} of {options.length}</span>
        </div>
      )}

      {tab === "pipeline" && (!config ? (
        <div className="empty">Import data and accept some strategies first.</div>
      ) : (
        <Section title="Pipeline configuration"
          subtitle="Stages run in order. The first failure rejects the strategy; later stages are recorded as not run.">
          <div className="form-grid">
            <label className="field span-2">
              <span className="field-label">Source run</span>
              <select value={sourceRunId} onChange={(e) => setSourceRunId(e.target.value)}>
                {runs.map((r) => (
                  <option key={r.run_id} value={r.run_id}>
                    {r.run_id} · {r.name || r.status} · {r.stats?.accepted ?? 0} accepted
                  </option>
                ))}
              </select>
              <span className="hint">Leave it to test a whole run, or pick
                strategies below to test only those.</span>
            </label>
            <label className="field">
              <span className="field-label">Bank name (optional)</span>
              <input value={config.bank_name || ""} placeholder="Stress survivors"
                onChange={(e) => patch("bank_name", e.target.value || null)} />
            </label>
            <label className="field">
              <span className="field-label">Random seed</span>
              <Num value={config.seed} step={1} onChange={(v) => patch("seed", v)} />
            </label>
            <div className="field span-2">
              <span className="field-label">Strategies to test</span>
              <div className="head-actions" style={{ marginBottom: 8 }}>
                <button className="btn tiny" onClick={() => setPicked(null)}>All in run</button>
                <button className="btn tiny" onClick={() => setPicked([])}>None</button>
                <span className="hint">{strategies} selected</span>
              </div>
              {options.length ? (
                <div style={{ display: "grid", gap: 4, maxHeight: 220, overflow: "auto" }}>
                  {shownOptions.map(([id, label]) => {
                    const info = infoById.get(id);
                    const isM = info?.metrics_is || {};
                    const oosM = info?.metrics_oos || {};
                    return (
                      <label key={id} style={{ display: "flex", gap: 8,
                        alignItems: "center", cursor: "pointer" }}>
                        <input type="checkbox"
                          checked={picked === null || picked.includes(id)}
                          onChange={() => togglePick(id)} />
                        <span className="mono">{label}</span>
                        {info && (
                          <span className="muted" style={{ fontSize: 11 }}>
                            score {fmt(info.score ?? 0, 1)} ·
                            IS Sharpe {fmt(isM.sharpe ?? 0, 2)} · PF {fmt(isM.profit_factor ?? 0, 2)} ·
                            OOS Sharpe {fmt(oosM.sharpe ?? 0, 2)} · PF {fmt(oosM.profit_factor ?? 0, 2)} ·
                            {pct((isM.win_rate ?? 0), 0)} win
                          </span>
                        )}
                      </label>
                    );
                  })}
                </div>
              ) : (
                <span className="hint">This run has no accepted strategies; open one
                  from the library to test it on its own.</span>
              )}
            </div>
          </div>

          <StageForm config={config} patchStage={patchStage} />

          <div className="callout" style={{ marginTop: 20 }}>
            <strong>{head(totalTests)}</strong> scenarios up front
            <span className="muted"> · {perStrategy} per strategy × {strategies} strategies
              {" · "}<b>{enabledStages}</b> of 10 stages enabled. Only enabled stages run
              — switch one off on its card to skip it.</span>
          </div>
          <div className="head-actions" style={{ marginTop: 16 }}>
            <button className="btn primary" disabled={!strategies || !perStrategy || starting}
              onClick={start}>{starting ? "Starting…" : "Start stress pipeline"}</button>
            <ReplaceBanks group="stress_testing" value={replaceBanks}
              sourceRunId={picked && picked.length ? null : sourceRunId}
              onChange={setReplaceBanks} />
            {!strategies && <span className="hint">The source run has no accepted strategies.</span>}
          </div>
        </Section>
      ))}

      {tab === "runs" && (
        <StressRunList runs={stressRuns} selectedId={stressId}
          onSelect={(id) => { setStressId(id); setTab("verdicts"); }} />
      )}

      {tab === "verdicts" && (current ? (
        <StressResults current={current} goBanks={goBanks} onSendToMt5={onSendToMt5} query={query} />
      ) : (
        <div className="empty">Pick a stress run above to see which strategies
          cleared each stage.</div>
      ))}
    </>
  );
}
