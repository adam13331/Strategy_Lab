import React, { useCallback, useEffect, useState } from "react";
import { api, setUnauthorizedHandler } from "./api";
import { ErrorBoundary, ErrorBox, Icon } from "./components";
import { LoginPage, type AuthStatus } from "./pages/Login";
import type { Config, IndicatorDef, RunInfo, SymbolInfo } from "./types";
import { Overview } from "./pages/Overview";
import { DataPage } from "./pages/Data";
import { GeneratePage } from "./pages/Generate";
import { RunsPage } from "./pages/Runs";
import { ValidatePage } from "./pages/Validate";
import { Mt5BacktestPage } from "./pages/Mt5Backtest";
import { IndicatorParityPage } from "./pages/IndicatorParity";
import { RetesterPage } from "./pages/Retester";
import { PortfolioPage } from "./pages/Portfolio";
import { BanksPage } from "./pages/Banks";
import { SettingsPage } from "./pages/Settings";

type Page =
  | "overview" | "data" | "generate" | "runs" | "validate" | "retester" | "mt5"
  | "indicator-parity" | "portfolio" | "library" | "settings";

const NAV: { label: string; items: { id: Page; label: string; icon: "overview" | "data" | "generate" | "runs" | "validate" | "play" | "portfolio" | "library" | "settings" }[] }[] = [
  { label: "Work", items: [
    { id: "overview", label: "Overview", icon: "overview" },
    { id: "data", label: "Data", icon: "data" },
  ] },
  { label: "Build", items: [
    { id: "generate", label: "Generate", icon: "generate" },
    { id: "runs", label: "Runs", icon: "runs" },
  ] },
  { label: "Prove", items: [
    { id: "validate", label: "Validate", icon: "validate" },
    { id: "retester", label: "Retester", icon: "validate" },
    { id: "mt5", label: "MT5 Backtester", icon: "play" },
    { id: "indicator-parity", label: "Indicator Parity", icon: "validate" },
  ] },
  { label: "Ship", items: [
    { id: "portfolio", label: "Portfolio", icon: "portfolio" },
    { id: "library", label: "Library", icon: "library" },
  ] },
  { label: "System", items: [
    { id: "settings", label: "Settings", icon: "settings" },
  ] },
];

export default function App() {
  const [page, setPage] = useState<Page>("overview");
  const [config, setConfig] = useState<Config | null>(null);
  const [symbols, setSymbols] = useState<SymbolInfo[]>([]);
  const [runs, setRuns] = useState<RunInfo[]>([]);
  const [catalogue, setCatalogue] = useState<IndicatorDef[]>([]);
  const [runId, setRunId] = useState<string | undefined>(undefined);
  const [selectedId, setSelectedId] = useState<string | undefined>(undefined);
  const [bankId, setBankId] = useState<string | undefined>(undefined);
  // A single strategy handed from a run or the library to the Validate page.
  const [proof, setProof] = useState<{ id?: string; ids?: string[] }>({});
  // Strategies sent from the stress verdicts to the MT5 Backtester page.
  const [mt5Ids, setMt5Ids] = useState<string[] | undefined>(undefined);
  // A composed portfolio sent from the Portfolio page to the MT5 Backtester.
  const [mt5Portfolio, setMt5Portfolio] = useState<any | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [auth, setAuth] = useState<AuthStatus | null>(null);
  const [bootTick, setBootTick] = useState(0);

  const refreshSymbols = useCallback(async () => {
    const s = await api.get<SymbolInfo[]>("/api/symbols");
    setSymbols(s);
    setConfig((c) => {
      if (!c) return c;
      if (c.symbols.length === 0 && s.length) return { ...c, symbols: [s[0].symbol] };
      return c;
    });
  }, []);

  const refreshRuns = useCallback(async () => {
    setRuns(await api.get<RunInfo[]>("/api/runs"));
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setAuth({ protected: false, authenticated: true });
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const status = await api.get<AuthStatus>("/api/auth/status");
        if (!alive) return;
        setAuth(status);
        // No longer checking status.protected - just proceed directly
        const [cfg, syms, rs, inds] = await Promise.all([
          api.get<Config>("/api/config/default"),
          api.get<SymbolInfo[]>("/api/symbols"),
          api.get<RunInfo[]>("/api/runs"),
          api.get<{ catalogue: IndicatorDef[] }>("/api/indicators"),
        ]);
        if (!alive) return;
        setConfig(cfg); setSymbols(syms); setRuns(rs); setCatalogue(inds.catalogue);
        setReady(true);
      } catch (e) { if (alive) setError(String(e)); }
    })();
    return () => { alive = false; };
  }, [bootTick]);

  async function logout() {
    // Logout no longer needed, but keep function for UI compatibility
    setAuth(null);
    setReady(false);
    setError(null);
  }

  useEffect(() => {
    if (runs.length && !runId) setRunId(runs[0].run_id);
  }, [runs.length]);

  async function openStrategy(id: string) {
    try {
      const d = await api.get<any>(`/api/strategies/${id}`);
      setRunId(d.run_id);
      setSelectedId(id);
      setPage("runs");
    } catch (e) { setError(String(e)); }
  }

  function openRun(id: string) {
    setRunId(id);
    setSelectedId(undefined);
    setPage("runs");
  }

  function startRun(id: string) {
    setRunId(id);
    setSelectedId(undefined);
    setPage("runs");
    refreshRuns();
  }

  function go(p: string) { setPage(p as Page); }

  function openProof(id: string | string[]) {
    if (Array.isArray(id)) {
      setSelectedId(undefined);
      setProof({ ids: id });
    } else {
      setSelectedId(id);
      setProof({ id });
    }
    setPage("validate");
  }

  if (!ready) {
    return (
      <div className="boot">
        <div className="boot-logo">SQX</div>
        {error ? <ErrorBox error={error} /> : <div className="muted">Connecting to the local engine…</div>}
        {error && <p className="muted">Start the backend with <code>uv run sqx serve</code>.</p>}
      </div>
    );
  }
  if (!config) return null;

  const liveRun = runs.find((r) => ["running", "queued", "stopping"].includes(r.status));

  return (
    <div className="app">
      <aside className="sidebar">
        <button className="brand" onClick={() => setPage("overview")}>
          <span className="brand-mark">SQX</span>
          <span>
            <strong>Strategy Lab</strong>
            <span>local workbench</span>
          </span>
        </button>
        {NAV.map((group) => (
          <div className="nav-group" key={group.label}>
            <span className="nav-label">{group.label}</span>
            <nav>
              {group.items.map((n) => (
                <button key={n.id} className={page === n.id ? "active" : ""}
                  aria-current={page === n.id ? "page" : undefined}
                  onClick={() => setPage(n.id)}>
                  <span className="nav-icon"><Icon name={n.icon as any} /></span>
                  {n.label}
                  {n.id === "runs" && runs.length > 0 && <span className="nav-count">{runs.length}</span>}
                </button>
              ))}
            </nav>
          </div>
        ))}
        <div className="sidebar-foot">
          <div className="dot-row">
            <span className={`live-dot ${liveRun ? "busy" : ""}`} />
            {liveRun ? `run ${liveRun.run_id} live` : "engine connected"}
          </div>
          <div>{symbols.length} instrument{symbols.length === 1 ? "" : "s"} · {runs.length} run{runs.length === 1 ? "" : "s"}</div>
          {auth?.protected && (
            <div className="signout-row">
              <span className="mono">{auth.username}</span>
              <button className="btn tiny ghost" onClick={logout}>Sign out</button>
            </div>
          )}
        </div>
      </aside>

      <main className="main">
        {error && <div className="global-error"><ErrorBox error={error} /></div>}

        <ErrorBoundary key={page}>
        {page === "overview" && (
          <Overview symbols={symbols} runs={runs} go={go} openRun={openRun} />
        )}
        {page === "data" && (
          <DataPage symbols={symbols} refresh={async () => { await refreshSymbols(); }} />
        )}
        {page === "generate" && (
          <GeneratePage config={config} setConfig={setConfig} catalogue={catalogue}
            symbols={symbols} refresh={async () => { await refreshSymbols(); }}
            onStarted={startRun} go={go} />
        )}
        {page === "runs" && (
          <RunsPage runs={runs} runId={runId} setRunId={(id) => { setRunId(id); setSelectedId(undefined); }}
            selectedId={selectedId} setSelectedId={setSelectedId}
            refreshRuns={refreshRuns} openStrategy={openStrategy} goGenerate={() => setPage("generate")}
            onProof={openProof} onSendToStress={openProof} />
        )}
        {page === "validate" && (
          <ValidatePage runs={runs}
            initialStrategyId={proof.id}
            initialStrategyIds={proof.ids}
            onSendToMt5={(ids) => { setMt5Ids(ids); setPage("mt5"); }}
            goBanks={(id) => { setBankId(id); setPage("library"); }} />
        )}
        {page === "retester" && <RetesterPage />}
        {page === "mt5" && (
          <Mt5BacktestPage
            initialStrategyIds={mt5Ids}
            initialPortfolio={mt5Portfolio}
            goBanks={(id) => { setBankId(id); setPage("library"); }} />
        )}
        {page === "indicator-parity" && <IndicatorParityPage />}
        {page === "portfolio" && (
          <PortfolioPage onRunMt5={(p) => {
            setMt5Portfolio(p);
            setPage("mt5");
          }} />
        )}
        {page === "library" && (
          <BanksPage key={bankId} initialBankId={bankId}
            openRun={(id) => { setBankId(undefined); openRun(id); }}
            onProof={openProof} />
        )}
        {page === "settings" && <SettingsPage key="settings" />}
        </ErrorBoundary>
      </main>
    </div>
  );
}
