import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../../api";
import { Badge, ErrorBox, Section } from "../../components";
import { usePolling } from "../../hooks";
import type { Mt5TesterRequest } from "../../api-types";
import type { BankInfo, BankStrategy, SymbolInfo } from "../../types";
import { StrategyTable } from "./StrategyTable";
import { TerminalSection } from "./TerminalSection";
import { TesterCard, PortfolioBox } from "./TesterCard";
import { TesterForm } from "./TesterForm";
import {
  FOLDER_KEY, LOGIN_KEY, SERVER_KEY,
  type BuildResult, type Check, type Compare, type PortfolioResult,
  type TesterLaunch, type TesterResult,
} from "./types";

/* The MT5 page container: terminal check, bank/strategy selection, export and
   compile, the tester launch and the SQX comparison. */
export function MT5BacktesterPage() {
  const [folder, setFolder] = useState(() => {
    try { return localStorage.getItem(FOLDER_KEY) || ""; } catch { return ""; }
  });

  // Persist the terminal folder whenever it changes so it is remembered across
  // sessions, and seed it from the backend's remembered path when missing.
  useEffect(() => {
    try { if (folder.trim()) localStorage.setItem(FOLDER_KEY, folder); } catch {}
  }, [folder]);
  useEffect(() => {
    if (folder.trim()) return;
    api.get<{ terminal_path?: string }>("/api/settings")
      .then((d) => { if (d?.terminal_path) setFolder(d.terminal_path); })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [check, setCheck] = useState<Check | null>(null);
  const [checking, setChecking] = useState(false);

  const [banks, setBanks] = useState<BankInfo[]>([]);
  const [bankId, setBankId] = useState("");
  const [rows, setRows] = useState<BankStrategy[]>([]);
  const [rowsLoading, setRowsLoading] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);

  const [symbols, setSymbols] = useState<SymbolInfo[]>([]);
  const [symbol, setSymbol] = useState("");
  const [fromDate, setFromDate] = useState("2020-01-01");
  const [toDate, setToDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [model, setModel] = useState(0);
  const [login, setLogin] = useState(() => {
    try { return localStorage.getItem(LOGIN_KEY) || ""; } catch { return ""; }
  });
  const [server, setServer] = useState(() => {
    try { return localStorage.getItem(SERVER_KEY) || ""; } catch { return ""; }
  });
  const [password, setPassword] = useState("");

  const [building, setBuilding] = useState(false);
  const [buildingPortfolio, setBuildingPortfolio] = useState(false);
  const [portfolio, setPortfolio] = useState<PortfolioResult | null>(null);
  const [results, setResults] = useState<BuildResult[]>([]);
  const [running, setRunning] = useState<string | null>(null);
  const [tester, setTester] = useState<TesterResult | null>(null);
  const [comparison, setComparison] = useState<Compare | null>(null);
  const [comparing, setComparing] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // The launch request returns immediately; the 30-second "did the tester
  // start?" check is polled here instead of holding the request open.
  const { data: launch } = usePolling<TesterLaunch>(
    tester?.launch_id ? `/api/mt5/tester/${tester.launch_id}` : null, 1000,
    (d) => d.status !== "starting");
  useEffect(() => {
    if (!launch) return;
    if (launch.status === "failed" && launch.error) setError(launch.error);
    else if (launch.status === "running") {
      setNote(`Tester run confirmed. The report appears here when it finishes.`);
    }
  }, [launch]);

  const runCheck = useCallback(async (raw: string, remember: boolean) => {
    setChecking(true); setError(null);
    try {
      const r = await api.post<Check>("/api/mt5/check", { path: raw });
      setCheck(r);
      if (remember) {
        try { localStorage.setItem(FOLDER_KEY, raw); } catch {}
      }
    } catch (e) { setError(String(e)); setCheck(null); }
    setChecking(false);
  }, []);

  useEffect(() => {
    if (folder.trim()) runCheck(folder, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    (async () => {
      try {
        const [b, s] = await Promise.all([
          api.get<BankInfo[]>("/api/banks"),
          api.get<SymbolInfo[]>("/api/symbols"),
        ]);
        setBanks(b);
        setSymbols(s);
        setSymbol((cur) => cur || s[0]?.symbol || "");
        const preferred = b.find((x) => x.group === "stress_testing") || b[0];
        setBankId((cur) => cur || preferred?.bank_id || "");
      } catch (e) { setError(String(e)); }
    })();
  }, []);

  useEffect(() => {
    if (!bankId) { setRows([]); return; }
    setRowsLoading(true);
    setSelected([]);
    setResults([]);
    api.get<BankInfo & { strategies: BankStrategy[] }>(`/api/banks/${bankId}`)
      .then((b) => setRows(b.strategies || []))
      .catch((e) => setError(String(e)))
      .finally(() => setRowsLoading(false));
  }, [bankId]);

  const terminalSymbols = check?.symbols || [];
  const symbolKnown = !symbol.trim() || terminalSymbols.length === 0
    || terminalSymbols.includes(symbol.trim());
  const symbolChoices = useMemo(() => {
    const out = [...terminalSymbols];
    for (const s of symbols) if (!out.includes(s.symbol)) out.push(s.symbol);
    return out;
  }, [terminalSymbols, symbols]);

  // Fill the tester symbol from what the terminal already knows, only when the
  // operator has not typed one yet; a typed symbol always wins.
  useEffect(() => {
    if (symbol.trim() || !terminalSymbols.length) return;
    const preferred = terminalSymbols.find((s) => symbols.some((x) => x.symbol === s));
    setSymbol(preferred || terminalSymbols[0]);
  }, [terminalSymbols, symbols, symbol]);

  const orderedBanks = useMemo(() => {
    const list = [...banks];
    list.sort((a, b) =>
      Number(b.group === "stress_testing") - Number(a.group === "stress_testing"));
    return list;
  }, [banks]);

  function toggle(id: string) {
    setSelected((cur) => cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]);
  }

  async function build() {
    if (!folder.trim()) { setError("Set the MetaTrader 5 folder first"); return; }
    if (!bankId) { setError("Choose a strategy bank"); return; }
    if (!selected.length) { setError("Select at least one strategy"); return; }
    setBuilding(true); setError(null); setNote(null); setResults([]); setTester(null);
    try {
      const r = await api.post<{ check: Check; results: BuildResult[] }>("/api/mt5/build", {
        path: folder, bank_id: bankId, strategy_ids: selected,
      });
      setCheck(r.check);
      setResults(r.results);
      const ok = r.results.filter((x) => x.compiled).length;
      setNote(`${ok}/${r.results.length} expert advisors compiled into Experts\\SQX.`);
    } catch (e) { setError(String(e)); }
    setBuilding(false);
  }

  async function buildPortfolio() {
    if (!folder.trim()) { setError("Set the MetaTrader 5 folder first"); return; }
    if (!bankId) { setError("Choose a strategy bank"); return; }
    if (!selected.length) { setError("Select at least one strategy"); return; }
    setBuildingPortfolio(true); setError(null); setNote(null); setPortfolio(null);
    try {
      const r = await api.post<PortfolioResult>("/api/mt5/build-portfolio", {
        path: folder, bank_id: bankId, strategy_ids: selected,
      });
      setCheck(r.check);
      setPortfolio(r);
      if (r.compiled) {
        setNote(`One EA with ${r.strategies.length} strategies compiled into `
          + `Experts\\SQX\\SQX_portfolio.mq5.`);
      } else {
        setError(r.error || `Portfolio compilation failed`
          + (r.errors ? ` (${r.errors} errors)` : "."));
      }
    } catch (e) { setError(String(e)); }
    setBuildingPortfolio(false);
  }

  async function runTester(strategyId: string) {
    if (!symbol.trim()) { setError("Enter the symbol to test on"); return; }
    setRunning(strategyId); setError(null); setNote(null);
    setTester(null); setComparison(null);
    try {
      const body: Mt5TesterRequest = {
        path: folder, bank_id: bankId, strategy_id: strategyId,
        symbol: symbol.trim(), from_date: fromDate, to_date: toDate,
        model, launch: true, login, server, password,
      };
      const r = await api.post<TesterResult, Mt5TesterRequest>(
        "/api/mt5/tester", body);
      setTester(r);
      if (r.error) { setError(r.error); return; }
      setNote(r.launch_id
        ? "Terminal started; waiting for the tester to confirm the run…"
        : r.note || `Tester config written: ${r.config}`);
    } catch (e) { setError(String(e)); }
    setRunning(null);
  }

  async function checkResult() {
    if (!tester) return;
    setComparing(true); setError(null);
    try {
      const r = await api.post<Compare>("/api/mt5/compare", {
        path: folder, bank_id: bankId, strategy_id: tester.strategy_id,
        from_date: tester.from, to_date: tester.to,
      });
      setComparison(r);
      if (!r.ready && r.message) setNote(r.message);
    } catch (e) { setError(String(e)); }
    setComparing(false);
  }

  const canBuild = Boolean(folder.trim() && selected.length);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>MT5 Backtester</h1>
          <p>
            Export stress-tested strategies as MQL5 experts, compile them with
            MetaEditor and run them in the MT5 strategy tester on a chosen symbol.
          </p>
        </div>
        <div className="head-actions">
          {check && (
            <Badge tone={check.ok ? "good" : "bad"}>
              {check.ok ? "terminal ready" : "terminal incomplete"}
            </Badge>
          )}
        </div>
      </header>

      <ErrorBox error={error} />
      {note && <div className="ok-box">{note}</div>}

      <TerminalSection folder={folder} setFolder={setFolder} runCheck={runCheck}
        checking={checking} check={check} />

      <Section title="Stress-tested strategies"
        subtitle="Survivors of the stress pipeline. Selected strategies are exported as SQX\*.mq5 and compiled.">
        <TesterForm orderedBanks={orderedBanks} bankId={bankId} setBankId={setBankId}
          symbol={symbol} setSymbol={setSymbol} symbolChoices={symbolChoices}
          symbolKnown={symbolKnown} terminalSymbols={terminalSymbols}
          fromDate={fromDate} setFromDate={setFromDate} toDate={toDate}
          setToDate={setToDate} model={model} setModel={setModel} login={login}
          setLogin={setLogin} server={server} setServer={setServer}
          password={password} setPassword={setPassword} />

        {orderedBanks.length === 0 && (
          <div className="empty small" style={{ marginTop: 12 }}>
            No strategy banks yet. Run the stress pipeline and let strategies survive.
          </div>
        )}

        <StrategyTable rows={rows} rowsLoading={rowsLoading} selected={selected}
          setSelected={setSelected} toggle={toggle} results={results} running={running}
          runTester={runTester} canTest={Boolean(check?.mql5.ok && symbol.trim())}
          building={building} buildingPortfolio={buildingPortfolio} canBuild={canBuild}
          onBuild={build} onBuildPortfolio={buildPortfolio} />

        {portfolio && <PortfolioBox portfolio={portfolio} />}

        {tester && (
          <TesterCard tester={tester} comparing={comparing}
            onCheck={checkResult} comparison={comparison} />
        )}
      </Section>
    </div>
  );
}
