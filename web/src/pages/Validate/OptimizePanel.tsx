import React, { useEffect, useState } from "react";
import { api, fmt, pct } from "../../api";
import { Badge, ErrorBox, Field, Section } from "../../components";
import type { BankInfo, BankStrategy } from "../../types";

type OptRow = {
  params: Record<string, number>;
  metrics_is: any;
  metrics_oos: any;
};

type OptResult = {
  strategy_id: string; metric: string; variants: number;
  baseline: OptRow; rows: OptRow[];
  best: OptRow & { spec: any };
};

type Check = { name: string; value: number; threshold: number; op: string; passed: boolean };
type ProfileResult = {
  rounds: number; pct: number; share_profitable: number;
  mean_net_return: number; median_net_return: number; std_net_return: number;
  median_sharpe: number; uniformity: number; checks: Check[]; passed: boolean;
};

const METRICS = [
  { value: "sharpe", label: "Sharpe" },
  { value: "return_dd", label: "Return / DD" },
  { value: "net_return", label: "Net return" },
  { value: "profit_factor", label: "Profit factor" },
  { value: "max_dd", label: "Max drawdown" },
];

/* Optimise one banked strategy and run the Optimization Profile /
   System Parameter Permutation check. Selection uses IS only. */
export function OptimizePanel() {
  const [banks, setBanks] = useState<BankInfo[]>([]);
  const [bankId, setBankId] = useState("");
  const [rows, setRows] = useState<BankStrategy[]>([]);
  const [strategyId, setStrategyId] = useState("");
  const [metric, setMetric] = useState("sharpe");
  const [variants, setVariants] = useState(24);
  const [rounds, setRounds] = useState(40);
  const [busy, setBusy] = useState<"" | "opt" | "profile" | "import">("");
  const [opt, setOpt] = useState<OptResult | null>(null);
  const [profile, setProfile] = useState<ProfileResult | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.get<BankInfo[]>("/api/banks").then((bs) => {
      setBanks(bs);
      setBankId((cur) => cur || bs[0]?.bank_id || "");
    }).catch((e) => setError(String(e)));
  }, []);

  useEffect(() => {
    if (!bankId) { setRows([]); return; }
    api.get<{ items: BankStrategy[] }>(`/api/banks/${bankId}/strategies?limit=1000`)
      .then((d) => {
        setRows(d.items || []);
        setStrategyId((cur) => (d.items || []).some((r) => r.strategy_id === cur)
          ? cur : (d.items?.[0]?.strategy_id || ""));
      })
      .catch((e) => setError(String(e)));
    setOpt(null); setProfile(null); setMessage(null);
  }, [bankId]);

  async function runOptimize() {
    if (!strategyId) return;
    setBusy("opt"); setError(null); setMessage(null); setOpt(null);
    try {
      const r = await api.post<OptResult, Record<string, unknown>>(
        `/api/strategies/${strategyId}/optimize`,
        { bank_id: bankId, metric, max_variants: variants });
      setOpt(r);
    } catch (e) { setError(String(e)); }
    finally { setBusy(""); }
  }

  async function runProfile() {
    if (!strategyId) return;
    setBusy("profile"); setError(null); setMessage(null); setProfile(null);
    try {
      const r = await api.post<ProfileResult, Record<string, unknown>>(
        `/api/strategies/${strategyId}/optimization-profile`,
        { bank_id: bankId, rounds });
      setProfile(r);
    } catch (e) { setError(String(e)); }
    finally { setBusy(""); }
  }

  async function importBest() {
    if (!opt) return;
    setBusy("import"); setError(null); setMessage(null);
    try {
      const data = await api.post<{ strategy_id: string; bank_id: string }, Record<string, unknown>>(
        "/api/strategies/import",
        {
          bank_id: bankId,
          strategy: {
            spec: opt.best.spec,
            symbol: opt.best.spec?.symbol,
            timeframe: opt.best.spec?.timeframe,
            direction: opt.best.spec?.direction,
            metrics_is: opt.best.metrics_is,
            metrics_oos: opt.best.metrics_oos,
            score: opt.best.metrics_is?.sharpe ?? 0,
          },
        });
      setMessage(`Imported ${data.strategy_id} into ${data.bank_id}.`);
    } catch (e) { setError(String(e)); }
    finally { setBusy(""); }
  }

  return (
    <Section title="Optimise"
      subtitle="Grid search over the integer indicator parameters one stored strategy already uses, plus the Optimization Profile check. Ranking uses in-sample only; OOS is reported, never selected on.">
      <ErrorBox error={error} />
      {message && <div className="ok-box">{message}</div>}

      <div className="form-grid">
        <Field label="Bank">
          <select value={bankId} onChange={(e) => setBankId(e.target.value)}>
            {banks.length === 0 && <option value="">No banks yet</option>}
            {banks.map((b) => (
              <option key={b.bank_id} value={b.bank_id}>{b.bank_id} · {b.name}</option>
            ))}
          </select>
        </Field>
        <Field label="Strategy">
          <select value={strategyId} onChange={(e) => setStrategyId(e.target.value)}>
            {rows.length === 0 && <option value="">No strategies</option>}
            {rows.map((r) => (
              <option key={r.strategy_id} value={r.strategy_id}>
                {r.strategy_id} · {r.symbol} {r.timeframe} · OOS Sharpe {fmt(r.metrics_oos?.sharpe)}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Rank by (IS)">
          <select value={metric} onChange={(e) => setMetric(e.target.value)}>
            {METRICS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
          </select>
        </Field>
        <Field label="Max variants">
          <input type="number" min={2} max={200} value={variants}
            onChange={(e) => setVariants(Math.max(2, Number(e.target.value)))} />
        </Field>
        <Field label="Profile rounds">
          <input type="number" min={5} max={400} value={rounds}
            onChange={(e) => setRounds(Math.max(5, Number(e.target.value)))} />
        </Field>
      </div>

      <div className="head-actions" style={{ marginTop: 12 }}>
        <button className="btn primary" onClick={runOptimize}
          disabled={!strategyId || busy !== ""}>
          {busy === "opt" ? "Optimising…" : "Run optimiser"}
        </button>
        <button className="btn" onClick={runProfile}
          disabled={!strategyId || busy !== ""}>
          {busy === "profile" ? "Running…" : "Optimization profile"}
        </button>
      </div>

      {opt && (
        <>
          <p className="hint" style={{ marginTop: 12 }}>
            {opt.variants} variants tested · ranked by IS {opt.metric}.
            Baseline OOS Sharpe {fmt(opt.baseline.metrics_oos?.sharpe)}.
          </p>
          <div className="bank-strategies-wrap">
            <table className="table">
              <thead><tr>
                <th>#</th><th>Parameters</th>
                <th className="num">IS Sharpe</th><th className="num">IS R/DD</th>
                <th className="num">IS trades</th>
                <th className="num">OOS Sharpe</th><th className="num">OOS R/DD</th>
              </tr></thead>
              <tbody>
                {opt.rows.map((r, i) => (
                  <tr key={i}>
                    <td className="muted">{i + 1}</td>
                    <td className="mono small">
                      {Object.entries(r.params).map(([k, v]) => `${k}=${v}`).join(" · ") || "current"}
                    </td>
                    <td className="num">{fmt(r.metrics_is?.sharpe)}</td>
                    <td className="num">{fmt(r.metrics_is?.return_dd)}</td>
                    <td className="num">{fmt(r.metrics_is?.trades, 0)}</td>
                    <td className="num">{fmt(r.metrics_oos?.sharpe)}</td>
                    <td className="num">{fmt(r.metrics_oos?.return_dd)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="head-actions" style={{ marginTop: 10 }}>
            <button className="btn small" onClick={importBest}
              disabled={busy !== "" || !bankId}>
              {busy === "import" ? "Importing…" : "Import best into bank"}
            </button>
          </div>
        </>
      )}

      {profile && (
        <div style={{ marginTop: 14 }}>
          <div className="stat-grid">
            <div className="stat"><span className="stat-label">Rounds</span>
              <span className="stat-value">{profile.rounds}</span>
              <span className="stat-sub">±{profile.pct}%</span></div>
            <div className="stat"><span className="stat-label">Profitable</span>
              <span className="stat-value">{pct(profile.share_profitable, 0)}</span></div>
            <div className="stat"><span className="stat-label">Avg net return</span>
              <span className="stat-value">{pct(profile.mean_net_return)}</span></div>
            <div className="stat"><span className="stat-label">Median Sharpe</span>
              <span className="stat-value">{fmt(profile.median_sharpe)}</span></div>
            <div className="stat"><span className="stat-label">Uniformity</span>
              <span className="stat-value">{fmt(profile.uniformity)}</span></div>
          </div>
          <table className="table" style={{ marginTop: 10 }}>
            <thead><tr><th>Check</th><th className="num">Value</th><th className="num">Threshold</th><th>Verdict</th></tr></thead>
            <tbody>
              {profile.checks.map((c) => (
                <tr key={c.name}>
                  <td>{c.name}</td>
                  <td className="num">{fmt(c.value)}</td>
                  <td className="num">{c.op} {fmt(c.threshold)}</td>
                  <td><Badge tone={c.passed ? "good" : "bad"}>{c.passed ? "pass" : "fail"}</Badge></td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="hint">Overall: <Badge tone={profile.passed ? "good" : "bad"}>
            {profile.passed ? "pass" : "fail"}</Badge></p>
        </div>
      )}
    </Section>
  );
}
