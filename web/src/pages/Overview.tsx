import React, { useEffect, useState } from "react";
import { api, fmt } from "../api";
import { Badge, Empty, PageHeader, Section, Stat } from "../components";
import type { BankInfo, CoverageSummary, RunInfo, StressRun, SymbolInfo } from "../types";

const FUNNEL: { key: string; label: string; tone: string }[] = [
  { key: "generated", label: "Tested", tone: "neutral" },
  { key: "structural_duplicate", label: "Structural duplicate", tone: "warn" },
  { key: "error", label: "Errors", tone: "bad" },
  { key: "is_fail", label: "Failed in-sample", tone: "bad" },
  { key: "ratio_fail", label: "Decay ratio", tone: "warn" },
  { key: "quick_fail", label: "Cross-checks", tone: "warn" },
  { key: "robust_fail", label: "Robustness", tone: "warn" },
  { key: "diversity", label: "Not diverse enough", tone: "accent" },
  { key: "oos_fail", label: "Failed OOS (enforced)", tone: "warn" },
  { key: "accepted", label: "Accepted", tone: "good" },
];

function Funnel({ data }: { data: { label: string; value: number; tone: string }[] }) {
  const base = Math.max(1, data[0]?.value ?? 1);
  return (
    <div>
      {data.map((d) => (
        <div className="funnel-row" key={d.label}>
          <span>{d.label}</span>
          <div className="funnel-track">
            <div className={`funnel-fill ${d.tone}`}
              style={{ width: `${Math.max(d.value > 0 ? 2 : 0, (d.value / base) * 100)}%` }} />
          </div>
          <b>{fmt(d.value, 0)}</b>
        </div>
      ))}
    </div>
  );
}

export function Overview({ symbols, runs, go, openRun }: {
  symbols: SymbolInfo[]; runs: RunInfo[];
  go: (p: string) => void; openRun: (id: string) => void;
}) {
  const [stressRuns, setStressRuns] = useState<StressRun[]>([]);
  const [banks, setBanks] = useState<BankInfo[]>([]);
  const [coverage, setCoverage] = useState<CoverageSummary | null>(null);

  useEffect(() => {
    let alive = true;
    api.get<StressRun[]>("/api/stress").then((d) => { if (alive) setStressRuns(d); }).catch(() => {});
    api.get<BankInfo[]>("/api/banks").then((d) => { if (alive) setBanks(d); }).catch(() => {});
    api.get<CoverageSummary>("/api/overview/coverage?limit=8")
      .then((d) => { if (alive) setCoverage(d); }).catch(() => {});
    return () => { alive = false; };
  }, []);

  const bars = symbols.reduce((a, s) => a + (s.rows || 0), 0);
  const accepted = runs.reduce((a, r) => a + Number(r.stats?.accepted || r.accepted || 0), 0);
  const attempts = runs.reduce((a, r) => a + Number(r.stats?.attempts || r.attempts || 0), 0);
  const stressSurvivors = stressRuns.reduce((a, r) => a + Number(r.survivors || 0), 0);
  const bankStrategies = banks.reduce((a, b) => a + Number(b.count || 0), 0);
  const live = runs.filter((r) => ["running", "queued", "stopping"].includes(r.status));

  const funnel = FUNNEL.map((k) => ({
    label: k.label,
    tone: k.tone,
    value: runs.reduce((a, r) => {
      const f = (r.funnel || r.stats?.funnel || {}) as Record<string, number>;
      return a + Number(f[k.key] || 0);
    }, 0),
  }));
  if (funnel[0].value === 0 && attempts > 0) funnel[0].value = attempts;

  const steps = [
    { n: "01", label: "Ingest", stat: `${symbols.length} instruments`, ready: symbols.length > 0 },
    { n: "02", label: "Generate", stat: `${runs.length} runs · ${accepted} accepted`, ready: runs.length > 0 },
    { n: "03", label: "Validate", stat: `${stressRuns.length} stress runs · ${stressSurvivors} survivors`, ready: stressRuns.length > 0 },
    { n: "04", label: "Bank", stat: `${banks.length} bank${banks.length === 1 ? "" : "s"} · ${bankStrategies} strategies`, ready: banks.length > 0 },
    { n: "05", label: "Compose", stat: "Portfolio from banked strategies", ready: bankStrategies > 0 },
  ];

  return (
    <div className="page">
      <PageHeader title="Overview"
        description="A local workbench for rule-based strategies: generate, validate against an untouched holdout, stress, bank, compose."
        actions={<button className="btn primary" onClick={() => go("generate")}>Configure a generation</button>} />

      <div className="stat-grid">
        <Stat label="Imported bars" value={bars.toLocaleString()}
          sub={symbols.map((s) => s.symbol).join(" · ") || "no data"} />
        <Stat label="Runs" value={runs.length}
          sub={live.length ? `${live.length} live now` : `${attempts.toLocaleString()} ideas tested`} />
        <Stat label="Accepted" value={accepted}
          sub={`${runs.filter((r) => r.status === "completed").length} completed runs`} />
        <Stat label="Banked" value={bankStrategies}
          sub={`${banks.length} bank${banks.length === 1 ? "" : "s"} · ${stressSurvivors} stress survivors`} />
      </div>

      <Section title="Pipeline" subtitle="Where the work stands. Every step lives in the sidebar.">
        <div className="flow">
          {steps.map((s) => (
            <div className="flow-step" key={s.n}>
              <span className="n">{s.n}</span>
              <strong>{s.label}</strong>
              <span>{s.stat}</span>
              <Badge tone={s.ready ? "good" : "neutral"}>{s.ready ? "ready" : "idle"}</Badge>
            </div>
          ))}
        </div>
      </Section>

      <div className="two-col">
        <Section title="Generation funnel" subtitle={`Aggregate across ${runs.length} run${runs.length === 1 ? "" : "s"}.`}>
          {runs.length === 0 ? (
            <Empty title="No runs yet">Configure a generation to see where candidates stop.</Empty>
          ) : <Funnel data={funnel} />}
        </Section>

        <Section title="Recent runs" subtitle="Open a run to see its funnel and strategies."
          right={<button className="btn tiny ghost" onClick={() => go("runs")}>All runs</button>}>
          {runs.length === 0 ? (
            <Empty title="No runs yet" />
          ) : (
            <table className="table">
              <thead>
                <tr><th>Run</th><th>Status</th><th className="num">Accepted</th><th className="num">Tested</th></tr>
              </thead>
              <tbody>
                {runs.slice(0, 7).map((r) => (
                  <tr key={r.run_id} className="clickable" onClick={() => openRun(r.run_id)}>
                    <td className="mono">{r.run_id}<span className="muted"> {r.name || ""}</span></td>
                    <td>
                      <Badge tone={r.status === "completed" ? "good" : r.status === "failed" ? "bad"
                        : r.status === "stopped" ? "warn" : "accent"}>{r.status}</Badge>
                    </td>
                    <td className="num">{fmt(r.stats?.accepted ?? r.accepted ?? 0, 0)}</td>
                    <td className="num">{fmt(r.stats?.attempts ?? r.attempts ?? 0, 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Section>
      </div>

      <Section title="Strategy space coverage"
        subtitle={`What accepted strategies in the last ${coverage?.run_count ?? 0} run${(coverage?.run_count ?? 0) === 1 ? "" : "s"} used. This is a sample of the search space, not a full map.`}>
        {!coverage ? (
          <div className="muted">Loading coverage…</div>
        ) : coverage.runs.length === 0 ? (
          <Empty title="No runs yet">Start a generation to see which indicators and rule shapes it covers.</Empty>
        ) : (
          <>
            {coverage.indicator_totals.length > 0 && (
              <div style={{ marginBottom: 14 }}>
                <div className="subhead">Indicators used across these runs</div>
                <div className="ind-outputs" style={{ marginTop: 0 }}>
                  {coverage.indicator_totals.map((ind) => (
                    <span key={ind.id} className="out-chip" title={ind.id}>
                      {ind.label}<small>{ind.count}</small>
                    </span>
                  ))}
                </div>
              </div>
            )}
            <div className="table-wrap">
              <table className="table">
                <thead><tr>
                  <th>Run</th><th>Status</th><th className="num">Accepted</th>
                  <th className="num">Tested</th><th>Indicators used</th>
                  <th>Rule shapes</th>
                </tr></thead>
                <tbody>
                  {coverage.runs.map((r) => (
                    <tr key={r.run_id} className="clickable" onClick={() => openRun(r.run_id)}>
                      <td className="mono">{r.run_id}<span className="muted"> {r.name || ""}</span></td>
                      <td>
                        <Badge tone={r.status === "completed" ? "good" : r.status === "failed" ? "bad"
                          : r.status === "stopped" ? "warn" : "accent"}>{r.status}</Badge>
                      </td>
                      <td className="num">{fmt(r.accepted, 0)}</td>
                      <td className="num">{fmt(r.tested, 0)}</td>
                      <td>
                        {r.indicators.length === 0 ? (
                          <span className="muted">None</span>
                        ) : (
                          <div className="ind-outputs" style={{ marginTop: 0 }}>
                            {r.indicators.map((ind) => (
                              <span key={ind.id} className="out-chip" title={ind.id}>
                                {ind.label}<small>{ind.count}</small>
                              </span>
                            ))}
                          </div>
                        )}
                      </td>
                      <td style={{ minWidth: 260 }}>
                        {r.rule_shapes.length === 0 ? (
                          <span className="muted">None</span>
                        ) : (
                          <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                            {r.rule_shapes.slice(0, 3).map((s) => (
                              <div key={s.shape} style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                                <span>{s.shape}</span>
                                <b className="mono">{s.count}</b>
                              </div>
                            ))}
                            {r.rule_shapes.length > 3 && (
                              <span className="muted">+{r.rule_shapes.length - 3} more shape{r.rule_shapes.length - 3 === 1 ? "" : "s"}</span>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </Section>

      <Section title="How a result is judged" subtitle="The rules the engine applies to every candidate.">
        <ul className="notes">
          <li>A strategy is selected on the in-sample region only.</li>
          <li>Out-of-sample is a holdout: shown on every result, never used to accept or reject.</li>
          <li>Entries fill on the next M1 open; stop loss takes precedence over take profit inside a bar.</li>
          <li>Cross-checks re-run the accepted candidate from a later bar, at double cost, and with missed trades.</li>
          <li>Stress runs never modify the source run; survivors are written to a separate bank.</li>
        </ul>
      </Section>
    </div>
  );
}
