import React, { useCallback, useEffect, useState } from "react";
import { api, fmt, perMin } from "../../api";
import {
  BankList, ErrorBox, Icon, Loading, PageHeader, ReplaceBanks, Section, Tabs,
} from "../../components";
import { AcceptancePanel } from "../Acceptance";
import { IndicatorsPanel } from "../Indicators";
import { RunOutcome } from "../../Rejections";
import type { RunRequest } from "../../api-types";
import type { Config, GenerationTemplate, IndicatorDef, RunInfo, SymbolInfo } from "../../types";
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
  const [templates, setTemplates] = useState<GenerationTemplate[]>([]);

  const upd = useCallback((fn: (c: Config) => void) => {
    const c = structuredClone(config); fn(c); setConfig(c);
  }, [config, setConfig]);

  const refreshTemplates = useCallback(async () => {
    try { setTemplates(await api.get<GenerationTemplate[]>("/api/generation-templates")); }
    catch { /* keep the current list */ }
  }, []);

  useEffect(() => {
    // Templates live on the server (data/generation_templates.json), so a new
    // server start shows the same list. Profiles saved by older builds exist
    // only in this browser: upload them once, then drop the local copy.
    (async () => {
      await refreshTemplates();
      let local: { name: string; config: Config }[] = [];
      try { local = JSON.parse(localStorage.getItem("sqx.profiles") || "[]"); } catch {}
      if (!Array.isArray(local) || local.length === 0) return;
      let migrated = true;
      for (const p of local) {
        if (!p?.name || !p?.config) continue;
        try { await api.post("/api/generation-templates", { name: p.name, config: p.config }); }
        catch { migrated = false; }
      }
      if (migrated) localStorage.removeItem("sqx.profiles");
      await refreshTemplates();
    })();
  }, [refreshTemplates]);

  async function saveTemplate() {
    const name = window.prompt("Template name");
    if (!name?.trim()) return;
    setError(null);
    try {
      await api.post("/api/generation-templates", { name: name.trim(), config });
      await refreshTemplates();
    } catch (e) { setError(String(e)); }
  }

  async function deleteTemplate() {
    if (templates.length === 0) return;
    const name = window.prompt(
      `Delete which template? ${templates.map((t) => t.name).join(", ")}`);
    if (!name?.trim()) return;
    setError(null);
    try {
      await api.del(`/api/generation-templates/${encodeURIComponent(name.trim())}`);
      await refreshTemplates();
    } catch (e) { setError(String(e)); }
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
            <span>{perMin(acc, active.elapsed)} accepted/min</span>
          </div>
          <div style={{ marginTop: 16 }}>
            <div className="reason-head">
              <strong>Why strategies were rejected</strong>
              <span className="muted small">
                {fmt(Math.max(0, (active.attempts ?? 0) - acc), 0)} rejected · sorted by count
              </span>
            </div>
            <RunOutcome reasons={active.reasons ?? active.stats?.reasons}
              funnel={active.funnel ?? active.stats?.funnel}
              config={active.config ?? config} accepted={acc} />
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
          const t = templates.find((x) => x.name === e.target.value);
          if (t) setConfig(structuredClone(t.config));
        }}>
          <option value="">Load template…</option>
          {templates.map((t) => (
            <option key={t.name} value={t.name} title={t.saved_at || undefined}>
              {t.name}
            </option>
          ))}
        </select>
        <button className="btn small" onClick={saveTemplate}>Save as template</button>
        {templates.length > 0 && (
          <button className="btn small icon" title="Delete a template"
            aria-label="Delete a template" onClick={deleteTemplate}>
            <Icon name="trash" size={14} />
          </button>
        )}
        <span className="muted small">
          {templates.length} saved on the server
        </span>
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
      {tab === "execution" && (
        <ExecutionTab config={config} upd={upd} symbols={symbols} go={go} />
      )}
      {tab === "rules" && <RulesTab config={config} upd={upd} />}
      {tab === "acceptance" && <AcceptancePanel config={config} setConfig={setConfig} />}
      {tab === "indicators" && <IndicatorsPanel config={config} setConfig={setConfig} catalogue={catalogue} />}

      <BankList title="Databanks"
        subtitle="Delete databanks from earlier generations. Deleting removes the bank and its stored equity and trades." />

      {busy && <Loading what="Checking configuration" />}
    </div>
  );
}
