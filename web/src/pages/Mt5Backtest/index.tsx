import React from "react";
import { api, dur, pct } from "../../api";
import { Badge, Empty, ErrorBoundary, ErrorBox, Field, Loading, Num, PageHeader, Section, Seg, Tabs, Toggle } from "../../components";
import type { BankInfo, Mt5ResultRow, Mt5Run } from "../../types";
import { Mt5Detail } from "./Results";

/* The parity backtester: pick strategies, run exported EAs in the real MT5
   tester, then compare the resulting trade list with ours.  By default both
   sides use the money management saved with each strategy, so a Retester
   risk % setup is checked with the same rule in MT5. */

type Settings = {
  model: number; symbol: string; data_symbol: string; from_date: string; to_date: string;
  deposit: number; leverage: string; lots: number; use_strategy_sizing: boolean;
  server_offset_hours: number;
  spread_pips: number; commission_per_lot: number;
  entry_time_sec: number; price_pips: number; match_window_sec: number;
  threshold: number; timeout_sec: number;
  symbol_map: Record<string, string>;
  data_symbol_map: Record<string, string>;
};

const DEFAULTS: Settings = {
  model: 1, symbol: "", data_symbol: "", from_date: "", to_date: "", deposit: 10000,
  leverage: "1:30", lots: 0.1, use_strategy_sizing: true, server_offset_hours: 0,
  spread_pips: 0,
  commission_per_lot: 0,
  entry_time_sec: 60, price_pips: 2, match_window_sec: 300,
  threshold: 0.95, timeout_sec: 1800,
  symbol_map: {}, data_symbol_map: {},
};

type Pick = { strategy_id: string; symbol: string; timeframe: string; label?: string };
type PortfolioRun = {
  strategy_ids: string[]; weights: Record<string, number>;
  exposure: number; label: string; symbol?: string; symbols?: string[];
};

export function Mt5BacktestPage(props: {
  goBanks?: (bankId?: string) => void; initialStrategyId?: string;
  initialStrategyIds?: string[]; initialPortfolio?: PortfolioRun;
}) {
  return (
    <div className="page">
      <PageHeader title="MT5 Backtester"
        description="Pick strategies from a stress bank or any generated strategy, compile their Expert Advisors and run them in the real MetaTrader 5 strategy tester. Each run is compared trade by trade with the Strategy Lab engine." />
      <Mt5BacktestPanel {...props} />
    </div>
  );
}

export function Mt5BacktestPanel({ goBanks, initialStrategyId, initialStrategyIds,
  initialPortfolio }: {
  goBanks?: (bankId?: string) => void; initialStrategyId?: string;
  initialStrategyIds?: string[]; initialPortfolio?: PortfolioRun;
}) {
  const [tab, setTab] = React.useState<"run" | "history">("run");
  const [banks, setBanks] = React.useState<BankInfo[]>([]);
  const [labSymbols, setLabSymbols] = React.useState<string[]>([]);
  const [bankId, setBankId] = React.useState("");
  const [pickFromAll, setPickFromAll] = React.useState(false);
  const [options, setOptions] = React.useState<Pick[]>([]);
  // Strategies handed over from the stress verdicts; they stay listed even
  // when the selected bank does not contain them.
  const [sentIds, setSentIds] = React.useState<string[]>([]);
  const [picked, setPicked] = React.useState<string[]>([]);
  const [portfolio, setPortfolio] = React.useState<PortfolioRun | null>(null);
  const [settings, setSettings] = React.useState<Settings>(DEFAULTS);
  const [path, setPath] = React.useState("");
  const [check, setCheck] = React.useState<any>(null);
  const [runs, setRuns] = React.useState<Mt5Run[]>([]);
  const [current, setCurrent] = React.useState<Mt5Run | null>(null);
  const [runId, setRunId] = React.useState<string | null>(null);
  const [detailId, setDetailId] = React.useState<string | null>(null);
  const [verdictFilter, setVerdictFilter] = React.useState<"all" | "pass" | "fail">("all");
  const [error, setError] = React.useState<string | null>(null);
  const [starting, setStarting] = React.useState(false);
  const [streamKey, setStreamKey] = React.useState(0);
  // A run opened from History is its own result view: hide the run setup.
  const [historyView, setHistoryView] = React.useState(false);
  const es = React.useRef<EventSource | null>(null);

  const set = (patch: Partial<Settings>) => setSettings((s) => ({ ...s, ...patch }));

  const refreshRuns = React.useCallback(async () => {
    try { setRuns(await api.get<Mt5Run[]>("/api/mt5/backtest")); }
    catch (e) { setError(String(e)); }
  }, []);

  React.useEffect(() => { refreshRuns(); }, [refreshRuns]);

  const activeRun = runs.find((r) =>
    ["queued", "running", "stopping"].includes(r.status));

  // Reopen the active test after a reload or navigation instead of showing
  // a second run form that the backend cannot start.
  React.useEffect(() => {
    if (!runId && activeRun) setRunId(activeRun.mt5_run_id);
  }, [activeRun, runId]);

  // The terminal folder is remembered on the server, so the page opens ready
  // to run instead of asking for the MT5 path on every visit.
  React.useEffect(() => {
    api.get<{ path?: string; spread_pips?: number; commission_per_lot?: number }>("/api/mt5/config")
      .then((c) => {
        if (c?.path) setPath((cur) => cur || c.path || "");
        if (c?.spread_pips != null) set({ spread_pips: c.spread_pips });
        if (c?.commission_per_lot != null) set({ commission_per_lot: c.commission_per_lot });
      })
      .catch(() => {});
  }, []);

  React.useEffect(() => {
    api.get<{ symbol: string }[]>("/api/symbols")
      .then((list) => setLabSymbols((list || []).map((s) => s.symbol).filter(Boolean)))
      .catch(() => {});
  }, []);

  React.useEffect(() => {
    api.get<BankInfo[]>("/api/banks")
      .then((list) => {
        setBanks(list);
        const stress = list.find((b) => b.group === "stress_testing" && b.count > 0);
        setBankId((current) => current || stress?.bank_id || list[0]?.bank_id || "");
      })
      .catch((e) => setError(String(e)));
  }, []);

  /* Survivors of the selected bank; when it has none, every generated
     strategy is offered so a validation run with no survivors can still be
     checked by hand. */
  React.useEffect(() => {
    let alive = true;
    if (pickFromAll) {
      api.get<{ items: any[] }>("/api/strategies?limit=500")
        .then((r) => {
          if (!alive) return;
          setOptions((r.items || []).map((s) => ({
            strategy_id: s.strategy_id, symbol: s.symbol, timeframe: s.timeframe,
            label: `${s.strategy_id} · ${s.symbol} ${s.timeframe}`,
          })));
        })
        .catch((e) => { if (alive) setError(String(e)); });
      return () => { alive = false; };
    }
    if (!bankId) { setOptions([]); return () => { alive = false; }; }
    api.get<{ strategies: any[] }>(`/api/banks/${encodeURIComponent(bankId)}`)
      .then((b) => {
        if (!alive) return;
        const rows = b.strategies || [];
        setOptions(rows.map((s) => ({
          strategy_id: s.strategy_id, symbol: s.symbol, timeframe: s.timeframe,
          label: `${s.strategy_id} · ${s.symbol} ${s.timeframe}`,
        })));
        if (!rows.length) setPickFromAll(true);
      })
      .catch((e) => { if (alive) setError(String(e)); });
    return () => { alive = false; };
  }, [bankId, pickFromAll]);

  React.useEffect(() => {
    if (initialStrategyId && !picked.length) setPicked([initialStrategyId]);
  }, [initialStrategyId]);

  React.useEffect(() => {
    if (!initialPortfolio) return;
    setPortfolio(initialPortfolio);
    setTab("run");
    setHistoryView(false);
    setRunId(null);
    setCurrent(null);
    setDetailId(null);
    setPicked([]);
    set({ symbol: initialPortfolio.symbol || "", symbol_map: {},
          data_symbol_map: {} });
  }, [initialPortfolio]);

  // A selection sent over from the stress pipeline replaces the current one.
  const sentKey = (initialStrategyIds || []).join("|");
  React.useEffect(() => {
    if (!initialStrategyIds?.length) return;
    setSentIds(initialStrategyIds);
    setPicked(initialStrategyIds);
    setTab("run");
  }, [sentKey]);

  const shownOptions = React.useMemo<Pick[]>(() => {
    const known = new Set(options.map((o) => o.strategy_id));
    const extra = sentIds.filter((id) => !known.has(id)).map((id) => ({
      strategy_id: id, symbol: "", timeframe: "", label: id,
    }));
    return extra.length ? [...extra, ...options] : options;
  }, [options, sentIds]);

  React.useEffect(() => {
    if (!settings.symbol && picked.length) {
      const row = shownOptions.find((o) => o.strategy_id === picked[0]);
      if (row?.symbol) set({ symbol: row.symbol });
    }
  }, [picked, shownOptions, settings.symbol]);

  React.useEffect(() => {
    if (!runId) { setCurrent(null); return; }
    let alive = true;
    es.current?.close();
    api.get<Mt5Run>(`/api/mt5/backtest/${runId}`)
      .then((r) => { if (alive) setCurrent(r); })
      .catch((e) => { if (alive) setError(String(e)); });
    const source = new EventSource(`/api/mt5/backtest/${runId}/events`);
    es.current = source;
    source.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        setCurrent((prev) => ({ ...(prev || {}), ...data } as Mt5Run));
        if (data.done) {
          source.close();
          refreshRuns();
          api.get<Mt5Run>(`/api/mt5/backtest/${runId}`)
            .then((r) => { if (alive) setCurrent(r); })
            .catch(() => {});
        }
      } catch {}
    };
    source.onerror = () => source.close();
    return () => { alive = false; source.close(); };
  }, [runId, refreshRuns, streamKey]);

  async function checkFolder() {
    setError(null);
    try { setCheck(await api.post<any>("/api/mt5/check", { path })); }
    catch (e) { setError(String(e)); setCheck(null); }
  }

  async function start() {
    if (portfolio) {
      if (!portfolio.strategy_ids.length) {
        setError("The portfolio has no strategies"); return;
      }
    } else if (!picked.length) {
      setError("Select at least one strategy"); return;
    }
    setStarting(true); setError(null);
    try {
      const common = {
        path,
        symbol: settings.symbol,
        data_symbol: settings.data_symbol,
        model: settings.model,
        from_date: settings.from_date,
        to_date: settings.to_date,
        deposit: settings.deposit,
        leverage: settings.leverage,
        lots: settings.lots,
        use_strategy_sizing: settings.use_strategy_sizing,
        server_offset_hours: settings.server_offset_hours,
        spread_pips: settings.spread_pips,
        commission_per_lot: settings.commission_per_lot,
        timeout_sec: settings.timeout_sec,
        tolerances: {
          entry_time_sec: settings.entry_time_sec,
          price_pips: settings.price_pips,
          match_window_sec: settings.match_window_sec,
          threshold: settings.threshold,
        },
      };
      const start = portfolio
        ? await api.post<Mt5Run>("/api/portfolio/backtest", {
            ...common,
            strategy_ids: portfolio.strategy_ids,
            weights: portfolio.weights,
            exposure: portfolio.exposure,
            label: portfolio.label,
            symbol_map: settings.symbol_map,
            data_symbol_map: settings.data_symbol_map,
          })
        : await api.post<Mt5Run>("/api/mt5/backtest", {
            ...common,
            bank_id: pickFromAll ? "" : bankId,
            strategy_ids: picked,
          });
      setHistoryView(false);
      setRunId(start.mt5_run_id);
      setCurrent(start);
      setDetailId(null);
      refreshRuns();
    } catch (e) { setError(String(e)); }
    finally { setStarting(false); }
  }

  async function stop() {
    if (!runId) return;
    try { await api.post(`/api/mt5/backtest/${runId}/stop`, {}); }
    catch (e) { setError(String(e)); }
  }

  async function endNow() {
    if (!runId) return;
    try { await api.post(`/api/mt5/backtest/${runId}/end`, {}); }
    catch (e) { setError(String(e)); }
  }

  async function resumeRun() {
    if (!runId) return;
    setError(null);
    try {
      const snap = await api.post<Mt5Run>(`/api/mt5/backtest/${runId}/resume`, {});
      setCurrent(snap);
      setDetailId(null);
      setStreamKey((k) => k + 1);
      refreshRuns();
    } catch (e) { setError(String(e)); }
  }

  const rows = React.useMemo<Mt5ResultRow[]>(() => {
    if (!current) return [];
    const byId = new Map<string, Mt5ResultRow>();
    for (const r of current.results || []) byId.set(r.strategy_id, r);
    for (const r of current.recent || []) {
      byId.set(r.strategy_id, { ...(byId.get(r.strategy_id) || {}), ...r } as Mt5ResultRow);
    }
    return [...byId.values()].sort((a, b) =>
      (b.similarity ?? -1) - (a.similarity ?? -1));
  }, [current]);

  const shownRows = React.useMemo(() => rows.filter((r) =>
    verdictFilter === "all" ? true
      : verdictFilter === "pass" ? r.verdict === "pass"
      : r.verdict === "fail"), [rows, verdictFilter]);
  const live = !!current && ["queued", "running", "stopping"].includes(current.status);
  const activeExists = live || !!activeRun;
  const hideSetup = historyView || activeExists;
  const total = current?.strategies_total
    ?? (current?.settings?.strategy_ids?.length ?? 0);
  const done = current?.strategies_done
    ?? rows.filter((r) => r.status !== "queued").length;
  const progress = total ? Math.min(100, (done / total) * 100) : 0;
  const canResume = !!current && !live
    && ["stopped", "failed", "interrupted"].includes(current.status)
    && total > done;
  const portfolioSymbols = React.useMemo(() => {
    if (!portfolio) return [] as string[];
    const list = portfolio.symbols?.length
      ? portfolio.symbols : [portfolio.symbol || ""];
    return Array.from(new Set(list.filter(Boolean)));
  }, [portfolio]);

  return (
    <div className="page-body">
      <Tabs
        tabs={[
          { id: "run", label: "Parity run" },
          { id: "history", label: "History", count: runs.length },
        ]}
        value={tab}
        onChange={(v) => {
          if (v === "run") {
            setHistoryView(false);
            setRunId(activeRun ? activeRun.mt5_run_id : null);
            setCurrent(null);
          }
          setTab(v);
        }}
      />

      {tab === "history" && (
        <Section title="MT5 parity runs"
          subtitle="Every tester run and how closely it matched our engine.">
          {!runs.length && <Empty title="No parity runs yet">Start one from the Parity run tab.</Empty>}
          {runs.length > 0 && (
            <div className="table-wrap">
              <table className="table">
                <thead><tr>
                  <th>Run</th><th>Status</th><th className="num">Strategies</th>
                  <th className="num">Passed</th><th className="num">Elapsed</th><th />
                </tr></thead>
                <tbody>
                  {runs.map((r) => (
                    <tr key={r.mt5_run_id}>
                      <td className="mono">{r.name || r.mt5_run_id}</td>
                      <td><Badge tone={r.status === "completed" ? "good"
                        : r.status === "failed" ? "bad"
                        : r.status === "stopped" ? "warn" : "accent"}>{r.status}</Badge></td>
                      <td className="num">{r.stats?.strategies_total ?? r.strategies_total ?? "—"}</td>
                      <td className="num">{r.stats?.passed ?? "—"}</td>
                      <td className="num">{dur(r.stats?.elapsed ?? r.elapsed)}</td>
                      <td>
                        <button className="btn small" onClick={() => {
                          setRunId(r.mt5_run_id); setTab("run"); setDetailId(null);
                          setHistoryView(true);
                        }}>Open</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>
      )}

      {tab === "run" && (
        <>
          {!hideSetup && portfolio && (
          <Section title="1 · Portfolio"
            subtitle="The composed portfolio from the Portfolio page. One multi-strategy EA runs in MT5, and each strategy trades its own symbol.">
            <div className="callout" style={{ marginBottom: 12 }}>
              <b>{portfolio.label}</b> · {portfolio.strategy_ids.length} strategies
              {" "}· exposure {settings.use_strategy_sizing ? portfolio.exposure : `${portfolio.exposure} · fixed lot`}
              <button className="btn small" style={{ marginLeft: 12 }}
                onClick={() => setPortfolio(null)}>Use bank strategies instead</button>
            </div>
            <div className="chips">
              {Object.entries(portfolio.weights).map(([sid, w]) => (
                <Badge key={sid} tone="neutral">{sid.slice(-8)} · {(w * 100).toFixed(1)}%</Badge>
              ))}
            </div>
          </Section>
          )}

          {!hideSetup && portfolio && (
          <Section title="1b · Portfolio symbols"
            subtitle="Each strategy uses its own symbol. Set the broker symbol for each one below; the EA adds them to Market Watch when it starts. Empty = same name as the portfolio symbol.">
            <div className="form-grid">
              {portfolioSymbols.map((sym) => (
                <React.Fragment key={sym}>
                  <Field label={`${sym} · MT5 tester symbol`}
                    hint="Broker symbol in MT5. Type a suffix such as .TICK if needed.">
                    <input value={settings.symbol_map[sym] ?? ""}
                      placeholder={sym}
                      onChange={(e) => set({
                        symbol_map: { ...settings.symbol_map, [sym]: e.target.value },
                      })} />
                  </Field>
                  <Field label={`${sym} · Lab data symbol`}
                    hint="Dataset symbol for our reference engine. Empty = same symbol.">
                    <select value={settings.data_symbol_map[sym] ?? ""}
                      onChange={(e) => set({
                        data_symbol_map: { ...settings.data_symbol_map, [sym]: e.target.value },
                      })}>
                      <option value="">Auto ({sym})</option>
                      {labSymbols.map((s) => <option key={s} value={s}>{s}</option>)}
                      {settings.data_symbol_map[sym]
                        && !labSymbols.includes(settings.data_symbol_map[sym]) && (
                        <option value={settings.data_symbol_map[sym]}>
                          {settings.data_symbol_map[sym]}
                        </option>
                      )}
                    </select>
                  </Field>
                </React.Fragment>
              ))}
            </div>
            {!portfolioSymbols.length && (
              <div className="callout">This portfolio has no symbols yet.</div>
            )}
          </Section>
          )}

          {!hideSetup && !portfolio && (
          <Section title="1 · Strategies"
            subtitle="Survivors of a validation bank, or any generated strategy when a bank has none.">
            {sentIds.length > 0 && (
              <div className="callout" style={{ marginBottom: 12 }}>
                <strong>{sentIds.length}</strong> strateg{sentIds.length === 1 ? "y" : "ies"}
                {" "}handed over from the stress pipeline and already ticked.
              </div>
            )}
            <div className="form-grid">
              <Field label="Bank">
                <select value={pickFromAll ? "__all__" : bankId}
                  onChange={(e) => {
                    const value = e.target.value;
                    setPicked([]);
                    if (value === "__all__") { setPickFromAll(true); return; }
                    setPickFromAll(false);
                    setBankId(value);
                  }}>
                  {banks.map((b) => (
                    <option key={b.bank_id} value={b.bank_id}>
                      {(b.group === "stress_testing" ? "Validation · " : "")
                        + (b.name || b.bank_id)} ({b.count})
                    </option>
                  ))}
                  <option value="__all__">All generated strategies</option>
                </select>
              </Field>
              <Field label="Selection">
                <div className="row-actions">
                  <button className="btn small" onClick={() => setPicked(shownOptions.map((o) => o.strategy_id))}>
                    Select all
                  </button>
                  <button className="btn small" onClick={() => setPicked([])}>Clear</button>
                </div>
              </Field>
            </div>
            {!shownOptions.length && (
              <div className="callout">
                This selection has no strategies. Pick another bank, or
                {" "}<b>All generated strategies</b>, to choose them by hand.
              </div>
            )}
            <div className="table-wrap" style={{ maxHeight: 320, overflow: "auto" }}>
              <table className="table">
                <thead><tr>
                  <th /><th>Strategy</th><th>Symbol</th><th>Timeframe</th>
                </tr></thead>
                <tbody>
                  {shownOptions.map((o) => {
                    const on = picked.includes(o.strategy_id);
                    return (
                      <tr key={o.strategy_id} onClick={() => setPicked((p) =>
                        on ? p.filter((id) => id !== o.strategy_id) : [...p, o.strategy_id])}
                        style={{ cursor: "pointer" }}>
                        <td><input type="checkbox" checked={on} readOnly /></td>
                        <td className="mono">{o.strategy_id}</td>
                        <td>{o.symbol}</td>
                        <td>{o.timeframe}</td>
                      </tr>
                    );
                  })}
                  {!shownOptions.length && (
                    <tr><td colSpan={4} className="muted">Nothing to select.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
            <div className="muted" style={{ marginTop: 8 }}>
              {picked.length} selected
            </div>
          </Section>
          )}

          {!hideSetup && (
          <Section title="2 · Tester"
            subtitle="One terminal, one strategy at a time. Signals use the strategy timeframe; fills always walk M1.">
            <div className="form-grid">
              <Field label="MT5 folder" hint="The folder that holds terminal64.exe. Checked once, remembered after.">
                <div className="row-actions">
                  <input value={path} placeholder="C:\\Program Files\\MetaTrader 5"
                    onChange={(e) => { setPath(e.target.value); setCheck(null); }} />
                  <button className="btn small" onClick={checkFolder}>Check</button>
                </div>
              </Field>
              <Field label={portfolio ? "MT5 chart symbol" : "MT5 tester symbol"}
                hint={portfolio
                  ? "Chart symbol for the tester window. Empty = the first portfolio symbol. Each strategy uses its own symbol above."
                  : "Broker symbol in the MT5 tester. Empty = the strategy's own symbol."}>
                <input value={settings.symbol} onChange={(e) => set({ symbol: e.target.value })}
                  placeholder="e.g. NAS100.TICK" />
              </Field>
              {!portfolio && (
              <Field label="Lab data symbol" hint="Dataset symbol for our engine. Empty = the strategy's own symbol, so a different tester name can still be compared.">
                <select value={settings.data_symbol}
                  onChange={(e) => set({ data_symbol: e.target.value })}>
                  <option value="">Auto (strategy symbol)</option>
                  {labSymbols.map((s) => <option key={s} value={s}>{s}</option>)}
                  {settings.data_symbol && !labSymbols.includes(settings.data_symbol) && (
                    <option value={settings.data_symbol}>{settings.data_symbol}</option>
                  )}
                </select>
              </Field>
              )}
              <Field label="Model">
                <select value={settings.model} onChange={(e) => set({ model: Number(e.target.value) })}>
                  <option value={1}>1 minute OHLC</option>
                  <option value={0}>Every tick</option>
                  <option value={2}>Open prices only</option>
                  <option value={4}>Every tick based on real ticks</option>
                </select>
              </Field>
              <Field label="From"><input type="date" value={settings.from_date}
                onChange={(e) => set({ from_date: e.target.value })} /></Field>
              <Field label="To"><input type="date" value={settings.to_date}
                onChange={(e) => set({ to_date: e.target.value })} /></Field>
              <Field label="Deposit"><Num value={settings.deposit} step={1000} min={100}
                onChange={(v) => set({ deposit: v })} suffix="USD" /></Field>
              <Field label="Leverage"><input value={settings.leverage}
                onChange={(e) => set({ leverage: e.target.value })} /></Field>
              <Field label="Money management" className="span-2"
                hint="On: both engines use the sizing saved in each strategy (fixed lot, risk %, lots per 10k or fixed $ risk). Off: force the fixed lot on both sides.">
                <Toggle value={settings.use_strategy_sizing}
                  onChange={(v) => set({ use_strategy_sizing: v })}
                  label="Use the strategy's saved sizing" />
              </Field>
              {!settings.use_strategy_sizing && (
                <Field label="Fixed lot" hint="Force this lot size on both sides.">
                  <Num value={settings.lots} step={0.01} min={0.01} onChange={(v) => set({ lots: v })} />
                </Field>
              )}
              <Field label="Server offset" hint="Broker time minus data time, in hours (often 2 or 3).">
                <Num value={settings.server_offset_hours} step={1} min={-12} max={12}
                  onChange={(v) => set({ server_offset_hours: v })} suffix="h" />
              </Field>
              <Field label="Spread" hint="The tester symbol's spread; the reference run pays the same.">
                <Num value={settings.spread_pips} step={0.5} min={0}
                  onChange={(v) => set({ spread_pips: v })} suffix="pips" />
              </Field>
              <Field label="Commission / lot" hint="Per side, account currency; the reference run pays the same.">
                <Num value={settings.commission_per_lot} step={1} min={0}
                  onChange={(v) => set({ commission_per_lot: v })} suffix="USD" />
              </Field>
            </div>
            {check && (
              <div className="callout">
                {check.ok ? "Terminal found" : "Terminal incomplete"}
                {" · MQL5 folder "}{check.mql5?.ok ? "found" : "missing"}
                {" · MetaEditor "}{check.metaeditor?.ok ? "found" : "missing"}
                {" · "}{check.symbols?.length ?? 0} symbols with history
                {check.notes?.length ? <> · {check.notes.join(" · ")}</> : null}
              </div>
            )}
            <div className="form-grid">
              <Field label="Entry time tolerance"><Num value={settings.entry_time_sec} step={10}
                min={0} onChange={(v) => set({ entry_time_sec: v })} suffix="s" /></Field>
              <Field label="Price tolerance"><Num value={settings.price_pips} step={0.5}
                min={0} onChange={(v) => set({ price_pips: v })} suffix="pips" /></Field>
              <Field label="Drift window"><Num value={settings.match_window_sec} step={60}
                min={0} onChange={(v) => set({ match_window_sec: v })} suffix="s" /></Field>
              <Field label="Pass threshold" hint="Share of trades that must match.">
                <Num value={settings.threshold} step={0.01} min={0} max={1}
                  onChange={(v) => set({ threshold: v })} /></Field>
            </div>
            <div className="row-actions" style={{ marginTop: 14 }}>
              <button className="btn primary" disabled={starting || live || (!portfolio && !picked.length)}
                onClick={start}>{starting ? "Starting…" : portfolio ? "Run portfolio in MT5" : `Run ${picked.length} in MT5`}</button>
              {canResume && <button className="btn primary" onClick={resumeRun}>Resume</button>}
            </div>
            <ErrorBox error={error} />
          </Section>
          )}

          {activeExists && !current?.results?.length && !current?.recent?.length && (
            <Loading what="MT5 tester is running" />
          )}

          {current && (
            <Section title="3 · Similarity"
              subtitle="Trade-by-trade alignment of our engine against the MT5 tester, plus both equity curves.">
              <div className="run-hero">
                <div className="run-progress">
                  <div className="run-progress-head">
                    <Badge tone={current.status === "completed" ? "good"
                      : current.status === "failed" ? "bad"
                      : current.status === "stopped" ? "warn" : "accent"}>{current.status}</Badge>
                    <span className="mono">{done} / {total} strategies</span>
                    <span className="muted">{dur(current.elapsed)}</span>
                  </div>
                  <div className="progress"><div style={{ width: `${progress}%` }} /></div>
                  {current.current && (
                    <div className="callout" style={{ marginTop: 12 }}>
                      <span className="mono">{current.current.strategy_id}</span>
                      {" · "}{current.current.stage}
                    </div>
                  )}
                  {current.error && <ErrorBox error={current.error} />}
                </div>
              </div>

              {(live || canResume) && (
                <div className="row-actions" style={{ marginBottom: 12 }}>
                  {live && <button className="btn" onClick={stop}>Stop after this strategy</button>}
                  {live && <button className="btn danger" onClick={endNow}>End now</button>}
                  {canResume && <button className="btn primary" onClick={resumeRun}>Resume</button>}
                </div>
              )}

              <ErrorBox error={error} />

              <div className="head-actions" style={{ marginBottom: 10 }}>
                <span className="muted small">Show</span>
                <Seg value={verdictFilter} small
                  options={[{ value: "all", label: "Both" },
                    { value: "pass", label: "Passed" },
                    { value: "fail", label: "Failed" }]}
                  onChange={setVerdictFilter} />
                <span className="muted small">{shownRows.length} of {rows.length}</span>
              </div>

              <div className="table-wrap scroll-pane">
                <table className="table">
                  <thead><tr>
                    <th>Strategy</th><th>Verdict</th><th className="num">Similarity</th><th />
                  </tr></thead>
                  <tbody>
                    {shownRows.map((r) => (
                      <tr key={r.strategy_id}>
                        <td className="mono">{r.strategy_id}</td>
                        <td>
                          {r.verdict
                            ? <Badge tone={r.verdict === "pass" ? "good" : "bad"}>{r.verdict}</Badge>
                            : <Badge tone="neutral">{r.status}</Badge>}
                        </td>
                        <td className="num">{pct(r.similarity ?? null, 1)}</td>
                        <td>
                          <button className="btn small" onClick={() => setDetailId(r.strategy_id)}>
                            Details
                          </button>
                        </td>
                      </tr>
                    ))}
                    {!shownRows.length && (
                      <tr><td colSpan={4} className="muted">
                        {rows.length ? "No strategy matches this filter." : "Waiting for the first strategy…"}
                      </td></tr>
                    )}
                  </tbody>
                </table>
              </div>

              {current.bank_id && goBanks && (
                <div className="callout" style={{ marginTop: 12 }}>
                  Source bank <span className="mono">{current.bank_id}</span>
                  <button className="btn small" style={{ marginLeft: 12 }}
                    onClick={() => goBanks(current.bank_id || undefined)}>Open bank</button>
                </div>
              )}

              {detailId && runId && (
                <ErrorBoundary key={`${runId}:${detailId}`} title="Could not show the details for this strategy.">
                  <Mt5Detail runId={runId} strategyId={detailId}
                    onClose={() => setDetailId(null)} />
                </ErrorBoundary>
              )}
            </Section>
          )}
        </>
      )}
    </div>
  );
}
