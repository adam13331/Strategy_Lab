import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "../api";
import {
  Badge, ErrorBox, Field, Loading, PageHeader, Section, Stat,
} from "../components";
import type {
  IndicatorDef, IndicatorParityJob, IndicatorParityResult, SymbolInfo,
} from "../types";

const TIMEFRAMES = ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"];
const MODELS = [
  { value: "0", label: "Every tick" },
  { value: "1", label: "1 minute OHLC" },
  { value: "2", label: "Open prices only" },
  { value: "3", label: "Math calculations" },
  { value: "4", label: "Every tick based on real ticks" },
];

type ParamValue = string | number;

type FormState = {
  indicator: string;
  symbol: string;
  timeframe: string;
  from_date: string;
  to_date: string;
  params: Record<string, ParamValue>;
  data_symbol: string;
  terminal: string;
  csv_path: string;
  abs_tol: string;
  rel_tol: string;
  warmup_bars: string;
  model: string;
  wait: string;
};

function isoDay(date: Date) {
  return date.toISOString().slice(0, 10);
}

function initialForm(): FormState {
  const today = new Date();
  const start = new Date(today.getTime() - 30 * 86400000);
  return {
    indicator: "",
    symbol: "",
    timeframe: "M30",
    from_date: isoDay(start),
    to_date: isoDay(today),
    params: {},
    data_symbol: "",
    terminal: "",
    csv_path: "",
    abs_tol: "0.0001",
    rel_tol: "0.000001",
    warmup_bars: "600",
    model: "1",
    wait: "600",
  };
}

function defaultsFor(ind: IndicatorDef | undefined): Record<string, ParamValue> {
  const out: Record<string, ParamValue> = {};
  for (const p of ind?.params || []) {
    out[p.name] = (p.choices && p.choices.length > 0) || p.text
      ? String(p.default)
      : Number(p.default);
  }
  return out;
}

function numText(value: number | null | undefined) {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (value !== 0 && Math.abs(value) < 0.0001) return value.toExponential(3);
  return Number(value.toFixed(6)).toString();
}

function jobTone(job: IndicatorParityJob): "good" | "bad" | "warn" | "accent" | "neutral" {
  if (job.status === "done") return job.passed ? "good" : "bad";
  if (job.status === "failed") return "bad";
  if (job.status === "running" || job.status === "queued") return "accent";
  return "neutral";
}

function jobLabel(job: IndicatorParityJob) {
  if (job.status === "done") return job.passed ? "PASS" : "FAIL";
  return job.status;
}

export function IndicatorParityPage() {
  const [catalogue, setCatalogue] = useState<IndicatorDef[]>([]);
  const [symbols, setSymbols] = useState<string[]>([]);
  const [form, setForm] = useState<FormState>(initialForm);
  const [history, setHistory] = useState<IndicatorParityJob[]>([]);
  const [job, setJob] = useState<IndicatorParityJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  const selected = useMemo(
    () => catalogue.find((i) => i.id === form.indicator), [catalogue, form.indicator]);

  const set = (patch: Partial<FormState>) => setForm((f) => ({ ...f, ...patch }));

  const refreshHistory = useCallback(async () => {
    try {
      const rows = await api.get<IndicatorParityJob[]>("/api/indicator-parity/runs?limit=25");
      setHistory(rows || []);
      return rows || [];
    } catch (e) {
      setError(String(e));
      return [];
    }
  }, []);

  const openJob = useCallback(async (jobId: string) => {
    setError(null);
    try {
      const next = await api.get<IndicatorParityJob>(`/api/indicator-parity/runs/${jobId}`);
      setJob(next);
    } catch (e) {
      setError(String(e));
    }
  }, []);

  useEffect(() => {
    let alive = true;
    Promise.all([
      api.get<{ catalogue: IndicatorDef[] }>("/api/indicators"),
      api.get<SymbolInfo[]>("/api/symbols"),
      api.get<{ path?: string }>("/api/mt5/config").catch(() => ({ path: "" })),
      api.get<IndicatorParityJob[]>("/api/indicator-parity/runs?limit=25").catch(() => []),
    ]).then(([inds, syms, cfg, rows]) => {
      if (!alive) return;
      const list = inds.catalogue || [];
      setCatalogue(list);
      const names = (syms || []).map((s) => s.symbol).filter(Boolean);
      setSymbols(names);
      setForm((f) => {
        const chosen = list.find((i) => i.id === f.indicator)
          || list.find((i) => i.id === "SqATR") || list[0];
        return {
          ...f,
          indicator: chosen?.id || f.indicator,
          params: Object.keys(f.params).length ? f.params : defaultsFor(chosen),
          symbol: f.symbol || names[0] || "",
          terminal: f.terminal || cfg?.path || "",
        };
      });
      const historyRows = rows || [];
      setHistory(historyRows);
      if (historyRows.length) {
        // The list endpoint omits result and log, so load the newest full run.
        api.get<IndicatorParityJob>(`/api/indicator-parity/runs/${historyRows[0].job_id}`)
          .then((full) => { if (alive) setJob(full); })
          .catch(() => {});
      }
    }).catch((e) => { if (alive) setError(String(e)); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Poll the current run until the background job finishes.
  useEffect(() => {
    if (!job || !["queued", "running"].includes(job.status)) return;
    const id = job.job_id;
    const timer = window.setInterval(async () => {
      try {
        const next = await api.get<IndicatorParityJob>(`/api/indicator-parity/runs/${id}`);
        setJob(next);
        if (!["queued", "running"].includes(next.status)) refreshHistory();
      } catch (e) {
        setError(String(e));
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [job?.job_id, job?.status, refreshHistory]);

  function chooseIndicator(id: string) {
    const ind = catalogue.find((i) => i.id === id);
    set({ indicator: id, params: defaultsFor(ind) });
  }

  function setParam(name: string, value: ParamValue) {
    setForm((f) => ({ ...f, params: { ...f.params, [name]: value } }));
  }

  async function startRun() {
    setError(null);
    setStarting(true);
    try {
      const params: Record<string, ParamValue> = {};
      for (const p of selected?.params || []) {
        const value = form.params[p.name] ?? p.default;
        if ((p.choices && p.choices.length > 0) || p.text) {
          params[p.name] = String(value);
        } else {
          const n = Number(value);
          params[p.name] = Number.isFinite(n) ? n : Number(p.default);
        }
      }
      const body = {
        indicator: form.indicator,
        symbol: form.symbol.trim(),
        timeframe: form.timeframe,
        from_date: form.from_date,
        to_date: form.to_date,
        params,
        data_symbol: form.data_symbol.trim(),
        terminal: form.terminal.trim(),
        csv_path: form.csv_path.trim(),
        abs_tol: Number(form.abs_tol) || 1e-4,
        rel_tol: Number(form.rel_tol) || 1e-6,
        warmup_bars: Number(form.warmup_bars) || 600,
        model: Number(form.model),
        wait: Number(form.wait) || 600,
      };
      const created = await api.post<IndicatorParityJob>("/api/indicator-parity/run", body);
      setJob(created);
      await refreshHistory();
    } catch (e) {
      setError(String(e));
    } finally {
      setStarting(false);
    }
  }

  const running = !!job && ["queued", "running"].includes(job.status);
  const result: IndicatorParityResult | null = job?.result || null;
  const csvPath = job?.comparison_csv || result?.comparison_csv || "";
  const outputRows = result ? Object.entries(result.outputs || {}) : [];
  const mismatchTotal = outputRows.reduce((n, [, rec]) => n + (rec.mismatches || 0), 0);
  const examples = outputRows.flatMap(([key, rec]) =>
    (rec.examples || []).map((ex) => ({ output: key, ...ex })));
  const passedOutputs = outputRows.filter(([, rec]) => rec.passed).length;

  return (
    <div className="page">
      <PageHeader
        title="Indicator Parity"
        description="Compare one SQX indicator's MT5 buffers with the Python engine bar by bar. This runs the MT5 Strategy Tester and shows the first mismatches for each output buffer." />

      <div className="page-body">
        <ErrorBox error={error} />

        <Section title="1 · Choose the indicator and window"
          subtitle="Close the MT5 terminal before you start. The dump EA is compiled and installed automatically.">
          <div className="form-grid">
            <Field label="Indicator" className="span-2">
              <select value={form.indicator} onChange={(e) => chooseIndicator(e.target.value)}>
                {catalogue.map((ind) => (
                  <option key={ind.id} value={ind.id}>{ind.label} ({ind.id})</option>
                ))}
              </select>
            </Field>
            <Field label="MT5 symbol" hint="The symbol name in MetaTrader 5, for example NAS100.TICK.">
              <input list="ip-symbols" value={form.symbol}
                onChange={(e) => set({ symbol: e.target.value })}
                placeholder="NAS100.TICK" />
              <datalist id="ip-symbols">
                {symbols.map((s) => <option key={s} value={s} />)}
              </datalist>
            </Field>
            <Field label="Timeframe">
              <select value={form.timeframe} onChange={(e) => set({ timeframe: e.target.value })}>
                {TIMEFRAMES.map((tf) => <option key={tf} value={tf}>{tf}</option>)}
              </select>
            </Field>
            <Field label="From date">
              <input type="date" value={form.from_date}
                onChange={(e) => set({ from_date: e.target.value })} />
            </Field>
            <Field label="To date (included)">
              <input type="date" value={form.to_date}
                onChange={(e) => set({ to_date: e.target.value })} />
            </Field>
          </div>
          {selected && (
            <div className="ind-outputs">
              {selected.outputs.map((o) => (
                <span key={o.key} className="out-chip">{o.label}<em>{o.kind}</em></span>
              ))}
            </div>
          )}
        </Section>

        <Section title="2 · Indicator settings"
          subtitle={selected?.description || "Settings use the indicator defaults when you do not change them."}
          right={<button className="btn small" onClick={() => set({ params: defaultsFor(selected) })}>
            Reset defaults
          </button>}>
          <div className="form-grid">
            {(selected?.params || []).map((p) => {
              const value = form.params[p.name] ?? p.default;
              if (p.choices && p.choices.length > 0) {
                return (
                  <Field key={p.name} label={`${p.label} (${p.name})`}>
                    <select value={String(value)}
                      onChange={(e) => setParam(p.name, e.target.value)}>
                      {p.choices.map((c) => <option key={c} value={c}>{c}</option>)}
                    </select>
                  </Field>
                );
              }
              if (p.text) {
                return (
                  <Field key={p.name} label={`${p.label} (${p.name})`}>
                    <input value={String(value)}
                      onChange={(e) => setParam(p.name, e.target.value)} />
                  </Field>
                );
              }
              return (
                <Field key={p.name} label={`${p.label} (${p.name})`}
                  hint={`${p.integer ? "Integer" : "Number"} · ${p.min} to ${p.max}`}>
                  <input type="number" value={Number(value)} min={p.min} max={p.max}
                    step={p.integer ? (p.step || 1) : "any"}
                    onChange={(e) => setParam(p.name, e.target.value === "" ? "" : Number(e.target.value))} />
                </Field>
              );
            })}
            {selected && !selected.params.length && (
              <div className="muted">This indicator has no settings.</div>
            )}
          </div>
        </Section>

        <Section title="3 · MT5 and comparison options"
          subtitle="The terminal folder is shared with the MT5 Backtester. Changes here apply only to this run.">
          <div className="form-grid">
            <Field label="MT5 folder" className="span-2"
              hint="The folder that holds terminal64.exe. Leave it empty to use the saved folder.">
              <input value={form.terminal}
                onChange={(e) => set({ terminal: e.target.value })}
                placeholder="C:\\Program Files\\MetaTrader 5" />
            </Field>
            <Field label="Local data symbol" hint="Only when the local dataset symbol differs from the MT5 symbol.">
              <input list="ip-symbols" value={form.data_symbol}
                onChange={(e) => set({ data_symbol: e.target.value })}
                placeholder="Leave empty to use MT5 symbol" />
            </Field>
            <Field label="Dump CSV (optional)"
              hint="Use an existing MT5 dump CSV and skip the Strategy Tester.">
              <input value={form.csv_path}
                onChange={(e) => set({ csv_path: e.target.value })}
                placeholder="Path to sqx_indicator_dump.csv" />
            </Field>
          </div>
          <details className="param-details" style={{ marginTop: 16, marginBottom: 0 }}>
            <summary>Advanced options <span className="muted">warm-up bars, model, tolerances, wait time</span></summary>
            <div className="form-grid" style={{ paddingBottom: 18 }}>
              <Field label="Warm-up bars before From date">
                <input type="number" min={0} value={form.warmup_bars}
                  onChange={(e) => set({ warmup_bars: e.target.value })} />
              </Field>
              <Field label="Tester model">
                <select value={form.model} onChange={(e) => set({ model: e.target.value })}>
                  {MODELS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
                </select>
              </Field>
              <Field label="Absolute tolerance">
                <input value={form.abs_tol} onChange={(e) => set({ abs_tol: e.target.value })} />
              </Field>
              <Field label="Relative tolerance">
                <input value={form.rel_tol} onChange={(e) => set({ rel_tol: e.target.value })} />
              </Field>
              <Field label="Wait for tester (seconds)">
                <input type="number" min={30} value={form.wait}
                  onChange={(e) => set({ wait: e.target.value })} />
              </Field>
            </div>
          </details>
          <div className="row-actions" style={{ marginTop: 16 }}>
            <button className="btn primary" disabled={starting || running} onClick={startRun}>
              {starting ? "Starting…" : running ? "Running…" : "Run comparison"}
            </button>
            {running && <span className="muted">MT5 Strategy Tester is running. This can take a minute.</span>}
          </div>
        </Section>

        {job && (
          <Section
            title={`Result · ${job.indicator} ${job.symbol} ${job.timeframe}`}
            subtitle={`${job.from_date} to ${job.to_date} · ${Object.entries(job.params || {})
              .map(([k, v]) => `${k}=${v}`).join(", ") || "default settings"}`}
            right={<Badge tone={jobTone(job)}>{jobLabel(job)}</Badge>}>
            {running && (
              <div>
                <Loading what={job.status === "queued" ? "Waiting to start" : "Running MT5 indicator comparison"} />
                <p className="muted" style={{ marginTop: 8 }}>
                  The page updates by itself when the run finishes.
                </p>
              </div>
            )}

            {job.status === "failed" && (
              <ErrorBox error={job.error || "The indicator comparison failed."} />
            )}

            {result && (
              <>
                <div className="stats4" style={{ marginBottom: 16 }}>
                  <Stat label="Bars compared" value={result.common_bars}
                    sub={`Python ${result.python_bars} · MT5 ${result.mt5_bars}`} />
                  <Stat label="Outputs passed" value={`${passedOutputs} / ${outputRows.length}`}
                    sub="Engine output buffers" />
                  <Stat label="Mismatches" value={mismatchTotal}
                    sub={`Tolerance ${result.abs_tol} / ${result.rel_tol}`} />
                  <Stat label="Elapsed" value={job.elapsed != null ? `${job.elapsed} s` : "—"}
                    sub={`Missing in MT5 ${result.missing_in_mt5} · in Python ${result.missing_in_python}`} />
                </div>

                {(result.missing_in_mt5 > 0 || result.missing_in_python > 0) && (
                  <div className="callout" style={{ marginBottom: 12 }}>
                    {result.missing_in_mt5 > 0 && (
                      <div><Badge tone="bad">fail</Badge>{" "}
                        Missing in MT5: {result.missing_in_mt5} bars
                        {result.missing_in_mt5_examples?.length
                          ? ` (first: ${result.missing_in_mt5_examples.join(", ")})` : ""}</div>
                    )}
                    {result.missing_in_python > 0 && (
                      <div style={{ marginTop: result.missing_in_mt5 > 0 ? 6 : 0 }}>
                        <Badge tone="warn">warning</Badge>{" "}
                        Extra MT5 bars not in local data: {result.missing_in_python}. They were ignored.
                        {result.missing_in_python_examples?.length
                          ? ` (first: ${result.missing_in_python_examples.join(", ")})` : ""}</div>
                    )}
                  </div>
                )}

                <div className="table-wrap">
                  <table className="table">
                    <thead><tr>
                      <th>Output</th><th className="num">Buffer</th>
                      <th className="num">Warm-up skipped</th><th className="num">Bars</th>
                      <th className="num">Mismatches</th><th className="num">Max |delta|</th>
                      <th className="num">Mean |delta|</th><th>Status</th>
                    </tr></thead>
                    <tbody>
                      {outputRows.map(([key, rec]) => (
                        <tr key={key}>
                          <td className="mono">{key}</td>
                          <td className="num">{rec.buffer}</td>
                          <td className="num">{rec.warmup_skipped ?? 0}</td>
                          <td className="num">{rec.compared}</td>
                          <td className="num">{rec.mismatches}</td>
                          <td className="num">{numText(rec.max_abs_diff)}</td>
                          <td className="num">{numText(rec.mean_abs_diff)}</td>
                          <td>
                            {rec.error
                              ? <Badge tone="bad">{rec.error}</Badge>
                              : <Badge tone={rec.passed ? "good" : "bad"}>
                                {rec.passed ? "PASS" : "FAIL"}
                              </Badge>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {examples.length > 0 && (
                  <>
                    <h3 className="subhead" style={{ marginTop: 16 }}>First mismatches</h3>
                    <div className="table-wrap scroll-pane">
                      <table className="table">
                        <thead><tr>
                          <th>Output</th><th>Time (UTC)</th>
                          <th className="num">Python</th><th className="num">MT5</th>
                          <th className="num">Delta</th>
                        </tr></thead>
                        <tbody>
                          {examples.slice(0, 60).map((ex, i) => (
                            <tr key={`${ex.output}-${ex.time}-${i}`}>
                              <td className="mono">{ex.output}</td>
                              <td className="mono">{ex.time}</td>
                              <td className="num">{numText(ex.python)}</td>
                              <td className="num">{numText(ex.mt5)}</td>
                              <td className="num">{numText(ex.diff)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}

                <div className="callout" style={{ marginTop: 14 }}>
                  <div>MT5 dump CSV: <span className="mono" style={{ wordBreak: "break-all" }}>{result.mt5_csv || "—"}</span></div>
                  {csvPath && (
                    <div style={{ marginTop: 4 }}>
                      Comparison CSV: <span className="mono" style={{ wordBreak: "break-all" }}>{csvPath}</span>
                      <a className="btn tiny" style={{ marginLeft: 10 }}
                        href={`/api/indicator-parity/runs/${job.job_id}/csv`}>Download</a>
                    </div>
                  )}
                </div>
              </>
            )}

            {job.log && (
              <details className="param-details" style={{ marginTop: 14, marginBottom: 0 }}>
                <summary>Run log <span className="muted">{job.log.split("\n").length} lines</span></summary>
                <pre style={{
                  whiteSpace: "pre-wrap", wordBreak: "break-word", fontSize: 12,
                  maxHeight: 240, overflow: "auto", margin: "0 0 16px",
                }}>{job.log}</pre>
              </details>
            )}
          </Section>
        )}

        <Section title="History" subtitle="Recent indicator comparisons. Select one to see its result.">
          {history.length === 0 && (
            <div className="muted">No indicator comparisons yet. Run one above.</div>
          )}
          {history.length > 0 && (
            <div className="table-wrap scroll-pane">
              <table className="table">
                <thead><tr>
                  <th>Indicator</th><th>Symbol</th><th>Timeframe</th>
                  <th>Window</th><th>Parameters</th><th>Verdict</th>
                  <th className="num">Elapsed</th><th>Started</th><th />
                </tr></thead>
                <tbody>
                  {history.map((row) => (
                    <tr key={row.job_id}
                      style={{ cursor: "pointer", background: job?.job_id === row.job_id ? "var(--surface-2)" : undefined }}
                      onClick={() => openJob(row.job_id)}>
                      <td className="mono">{row.indicator}</td>
                      <td>{row.symbol || "—"}</td>
                      <td>{row.timeframe}</td>
                      <td className="mono">{row.from_date} .. {row.to_date}</td>
                      <td className="mono" style={{ maxWidth: 220, overflow: "hidden", textOverflow: "ellipsis" }}>
                        {Object.entries(row.params || {}).map(([k, v]) => `${k}=${v}`).join(", ") || "default"}
                      </td>
                      <td><Badge tone={jobTone(row)}>{jobLabel(row)}</Badge></td>
                      <td className="num">{row.elapsed != null ? `${row.elapsed} s` : "—"}</td>
                      <td>{row.created_at ? new Date(row.created_at * 1000).toLocaleString() : "—"}</td>
                      <td>
                        <button className="btn small" onClick={(e) => {
                          e.stopPropagation(); openJob(row.job_id);
                        }}>Open</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Section>
      </div>
    </div>
  );
}
