import React, { useCallback, useEffect, useState } from "react";
import { api, fmt } from "../../api";
import {
  BankList, ErrorBox, Icon, Loading, PageHeader, ReplaceBanks, Section, Tabs,
} from "../../components";
import { AcceptancePanel } from "../Acceptance";
import { IndicatorsPanel } from "../Indicators";
import type { RunRequest } from "../../api-types";
import type { Config, IndicatorDef, RunInfo, SymbolInfo } from "../../types";
import { ExecutionTab } from "./ExecutionTab";
import { RulesTab } from "./RulesTab";
import { SetupTab } from "./SetupTab";

type Tab = "setup" | "execution" | "rules" | "acceptance" | "indicators";

/* The generation page container: the live run banner, profiles, the preflight
   and start action. The tab bodies live in their own modules. */
export function GeneratePage({ config, setConfig, catalogue, symbols, refresh, onStarted, go }: {
  config: Config; setConfig: (c: Config) => void; catalogue: IndicatorDef[];
  symbols: SymbolInfo[]; refresh: () => Promise<void>;
  onStarted: (id: string) => void; go: (p: string) => void;
}) {
  const [tab, setTab] = useState<Tab>("setup");
  const [error, setError] = useState<string | null>(null);
  const [pre, setPre] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [replaceBanks, setReplaceBanks] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [active, setActive] = useState<RunInfo | null>(null);
  const [profiles, setProfiles] = useState<{ name: string; config: Config }[]>(() => {
    try { return JSON.parse(localStorage.getItem("sqx.profiles") || "[]"); } catch { return []; }
  });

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
        <BankList title="Databanks"
          subtitle="Delete databanks from earlier generations. Deleting removes the bank and its stored equity and trades." />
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
        <SetupTab config={config} upd={upd} symbols={symbols} refresh={refresh} go={go} />
      )}
      {tab === "execution" && <ExecutionTab config={config} upd={upd} />}
      {tab === "rules" && <RulesTab config={config} upd={upd} />}
      {tab === "acceptance" && <AcceptancePanel config={config} setConfig={setConfig} />}
      {tab === "indicators" && <IndicatorsPanel config={config} setConfig={setConfig} catalogue={catalogue} />}

      <BankList title="Databanks"
        subtitle="Delete databanks from earlier generations. Deleting removes the bank and its stored equity and trades." />

      {busy && <Loading what="Checking configuration" />}
    </div>
  );
}
