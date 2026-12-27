import React, { useCallback, useEffect, useMemo, useState } from "react";
import { api } from "./api";
import type { BankInfo, SymbolInfo } from "./types";

/* ------------------------------------------------------------------ icons */
/* One set, 16px, 1.5 stroke, inherits the text role's color. */
const PATHS: Record<string, React.ReactNode> = {
  overview: (
    <>
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M3 9h18M9 21V9" />
    </>
  ),
  data: (
    <>
      <ellipse cx="12" cy="5" rx="8" ry="3" />
      <path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5" />
      <path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" />
    </>
  ),
  generate: (
    <>
      <path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h10M18 18h2" />
      <circle cx="15" cy="6" r="2" />
      <circle cx="9" cy="12" r="2" />
      <circle cx="16" cy="18" r="2" />
    </>
  ),
  runs: <path d="M3 12h4l3-7 4 14 3-7h4" />,
  validate: (
    <>
      <path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z" />
      <path d="M9 12l2 2 4-4" />
    </>
  ),
  portfolio: (
    <>
      <path d="M12 3l9 5-9 5-9-5z" />
      <path d="M3 13l9 5 9-5" />
    </>
  ),
  library: (
    <>
      <rect x="3" y="4" width="18" height="4" rx="1" />
      <path d="M5 8v11a1 1 0 001 1h12a1 1 0 001-1V8" />
      <path d="M10 12h4" />
    </>
  ),
  pipeline: (
    <>
      <circle cx="6" cy="6" r="2" />
      <circle cx="18" cy="18" r="2" />
      <path d="M8 6h6a4 4 0 010 8H9a4 4 0 000 8h7" />
    </>
  ),
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.7 1.7 0 00.3 1.8l.1.1a2 2 0 11-2.8 2.8l-.1-.1a1.7 1.7 0 00-1.8-.3 1.7 1.7 0 00-1 1.5V21a2 2 0 11-4 0v-.1a1.7 1.7 0 00-1.1-1.5 1.7 1.7 0 00-1.8.3l-.1.1a2 2 0 11-2.8-2.8l.1-.1a1.7 1.7 0 00.3-1.8 1.7 1.7 0 00-1.5-1H3a2 2 0 110-4h.1a1.7 1.7 0 001.5-1.1 1.7 1.7 0 00-.3-1.8l-.1-.1a2 2 0 112.8-2.8l.1.1a1.7 1.7 0 001.8.3H9a1.7 1.7 0 001-1.5V3a2 2 0 114 0v.1a1.7 1.7 0 001 1.5 1.7 1.7 0 001.8-.3l.1-.1a2 2 0 112.8 2.8l-.1.1a1.7 1.7 0 00-.3 1.8V9a1.7 1.7 0 001.5 1H21a2 2 0 110 4h-.1a1.7 1.7 0 00-1.5 1z" />
    </>
  ),
  play: <path d="M8 5l11 7-11 7z" />,
  stop: <rect x="6" y="6" width="12" height="12" rx="2" />,
  download: (
    <>
      <path d="M12 4v11M8 11l4 4 4-4" />
      <path d="M4 20h16" />
    </>
  ),
  upload: (
    <>
      <path d="M12 15V4M8 8l4-4 4 4" />
      <path d="M4 20h16" />
    </>
  ),
  close: <path d="M6 6l12 12M18 6L6 18" />,
  check: <path d="M4 12l5 5L20 6" />,
  alert: (
    <>
      <path d="M12 4l9 16H3z" />
      <path d="M12 10v4M12 17v.5" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 11a8 8 0 10-2.3 5.7" />
      <path d="M20 4v7h-7" />
    </>
  ),
  chevron: <path d="M9 6l6 6-6 6" />,
  plus: <path d="M12 5v14M5 12h14" />,
  trash: (
    <>
      <path d="M4 7h16M9 7V4h6v3" />
      <path d="M6 7l1 13h10l1-13" />
    </>
  ),
};

export function Icon({ name, size = 16 }: { name: keyof typeof PATHS; size?: number }) {
  return (
    <svg
      width={size} height={size} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth={1.5} strokeLinecap="round"
      strokeLinejoin="round" aria-hidden="true" focusable="false"
    >
      {PATHS[name]}
    </svg>
  );
}

/* ------------------------------------------------------------------ layout */
export function PageHeader({ title, description, actions }: {
  title: string; description?: string; actions?: React.ReactNode;
}) {
  return (
    <header className="page-head">
      <div>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="head-actions">{actions}</div>}
    </header>
  );
}

export function Tabs<T extends string>({ tabs, value, onChange }: {
  tabs: { id: T; label: string; count?: number }[]; value: T; onChange: (v: T) => void;
}) {
  return (
    <div className="tabs" role="tablist">
      {tabs.map((t) => (
        <button key={t.id} role="tab" aria-selected={value === t.id}
          className={value === t.id ? "active" : ""} onClick={() => onChange(t.id)}>
          {t.label}
          {t.count !== undefined && <span className="count">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function Section({ title, subtitle, right, children }: {
  title: string; subtitle?: string; right?: React.ReactNode; children: React.ReactNode;
}) {
  return (
    <section className="section">
      <div className="section-head">
        <div>
          <h2>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        {right}
      </div>
      {children}
    </section>
  );
}

export function Field({ label, hint, children, className = "" }: {
  label: string; hint?: string; children: React.ReactNode; className?: string;
}) {
  return (
    <label className={`field ${className}`}>
      <span className="field-label">{label}</span>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </label>
  );
}

export function Num({ value, onChange, step = 1, min, max, suffix }: {
  value: number; onChange: (v: number) => void; step?: number;
  min?: number; max?: number; suffix?: string;
}) {
  return (
    <span className="num-wrap">
      <input
        type="number"
        value={Number.isFinite(value) ? value : 0}
        step={step}
        min={min}
        max={max}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      {suffix && <span className="suffix">{suffix}</span>}
    </span>
  );
}

export function Toggle({ value, onChange, label }: {
  value: boolean; onChange: (v: boolean) => void; label?: string;
}) {
  return (
    <button
      type="button"
      className={`toggle ${value ? "on" : ""}`}
      onClick={() => onChange(!value)}
      aria-pressed={value}
      aria-label={label || (value ? "Enabled" : "Disabled")}
      title={label || (value ? "Enabled" : "Disabled")}
    >
      <span className="knob" />
      {label && <span>{label}</span>}
    </button>
  );
}

export function Seg<T extends string>({ value, options, onChange, small }: {
  value: T; options: { value: T; label: string }[]; onChange: (v: T) => void; small?: boolean;
}) {
  return (
    <div className={`seg ${small ? "small" : ""}`} role="group">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          className={value === o.value ? "active" : ""}
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function RangeRow({ min, max, step, onChange, stepLabel = "step" }: {
  min: number; max: number; step: number;
  onChange: (v: { min: number; max: number; step: number }) => void;
  stepLabel?: string;
}) {
  return (
    <div className="range-row">
      <label>min <input type="number" value={min} step={step}
        onChange={(e) => onChange({ min: Number(e.target.value), max, step })} /></label>
      <label>max <input type="number" value={max} step={step}
        onChange={(e) => onChange({ min, max: Number(e.target.value), step })} /></label>
      <label>{stepLabel} <input type="number" value={step} step={step || 1}
        onChange={(e) => onChange({ min, max, step: Number(e.target.value) })} /></label>
    </div>
  );
}

export function Badge({ children, tone = "neutral", plain }: {
  children: React.ReactNode; tone?: "neutral" | "good" | "bad" | "warn" | "accent"; plain?: boolean;
}) {
  return <span className={`badge ${tone} ${plain ? "plain" : ""}`}>{children}</span>;
}

export function Stat({ label, value, sub }: { label: string; value: React.ReactNode; sub?: string }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {sub && <span className="stat-sub">{sub}</span>}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <div className="empty">
      <h3>{title}</h3>
      {children && <p>{children}</p>}
    </div>
  );
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <div className="loading"><span className="spinner" /> {what}…</div>;
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="error-box">{error}</div>;
}

export function DaysPicker({ days, onChange }: {
  days: number[]; onChange: (d: number[]) => void;
}) {
  const names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  return (
    <div className="days">
      {names.map((n, i) => (
        <button key={n} type="button" className={days.includes(i) ? "active" : ""}
          aria-pressed={days.includes(i)}
          onClick={() => onChange(days.includes(i) ? days.filter((d) => d !== i)
            : [...days, i].sort())}>{n}</button>
      ))}
    </div>
  );
}

/* -------------------------------------------------------------- split rail */
export function SplitRail({ is, oos }: { is: number; oos: number }) {
  const total = Math.max(1, is + oos);
  const pct = (n: number) => Math.round((n / total) * 100);
  return (
    <div>
      <div className="split-rail" role="img"
        aria-label={`In-sample ${is} days, out-of-sample ${oos} days`}>
        <span className="seg-i" style={{ flexGrow: is }} title={`IS ${is} days`} />
        <span className="seg-o" style={{ flexGrow: oos }} title={`OOS ${oos} days`} />
      </div>
      <div className="split-rail-legend">
        <span>IS <b>{pct(is)}%</b></span>
        <span>OOS <b>{pct(oos)}%</b></span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------- chart */
type EquityPoint = { ts: string; equity: number; segment?: string };

export function LineChart({ data, splitTs, height = 260, label = "Equity curve" }: {
  data: EquityPoint[]; splitTs?: string; height?: number; label?: string;
}) {
  const chart = useMemo(() => {
    if (!data.length) return null;
    const W = 1000, H = height, P = { l: 58, r: 14, t: 16, b: 26 };
    const maxPts = 900;
    const step = Math.max(1, Math.floor(data.length / maxPts));
    const pts = data.filter((_, i) => i % step === 0 || i === data.length - 1);
    const vals = pts.map((d) => d.equity);
    let lo = Math.min(...vals), hi = Math.max(...vals);
    const pad = (hi - lo) * 0.08 || Math.max(1, hi * 0.01);
    lo -= pad; hi += pad;
    const x = (i: number) => P.l + (i / Math.max(1, pts.length - 1)) * (W - P.l - P.r);
    const y = (v: number) => P.t + (1 - (v - lo) / Math.max(1e-9, hi - lo)) * (H - P.t - P.b);
    const path = pts.map((d, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(d.equity).toFixed(1)}`).join(" ");
    const area = `${path} L${x(pts.length - 1)},${H - P.b} L${P.l},${H - P.b} Z`;

    const boundary = (ts?: string) => {
      if (!ts) return null;
      const idx = pts.findIndex((d) => d.ts >= ts);
      return idx > 0 ? idx : null;
    };
    const oosIdx = boundary(splitTs);
    const grid = [0, 0.25, 0.5, 0.75, 1].map((f) => ({ y: y(lo + (hi - lo) * f), v: lo + (hi - lo) * f }));

    const bands: { x0: number; x1: number; cls: string; name: string }[] = [];
    const firstOos = oosIdx ?? pts.length;
    bands.push({ x0: P.l, x1: x(firstOos), cls: "band-is", name: "IS" });
    if (oosIdx !== null) {
      bands.push({ x0: x(oosIdx), x1: x(pts.length - 1), cls: "band-oos", name: "OOS" });
    }
    return { W, H, P, path, area, grid, bands, oosIdx, x, pts };
  }, [data, splitTs, height]);

  if (!chart) return <div className="empty-chart">No equity data</div>;
  return (
    <div className="chart">
      <svg viewBox={`0 0 ${chart.W} ${chart.H}`} role="img" aria-label={label}>
        {chart.bands.map((b) => (
          <rect key={b.name} x={b.x0} y={chart.P.t}
            width={Math.max(0, b.x1 - b.x0)} height={chart.H - chart.P.t - chart.P.b}
            className={b.cls} />
        ))}
        {chart.grid.map((g, i) => (
          <g key={i}>
            <line x1={chart.P.l} x2={chart.W - chart.P.r} y1={g.y} y2={g.y} className="grid-line" />
            <text x={chart.P.l - 8} y={g.y + 3.5} textAnchor="end" className="axis">
              {g.v.toFixed(0)}
            </text>
          </g>
        ))}
        <path d={chart.area} className="eq-area" />
        <path d={chart.path} className="eq-line" />
        {chart.oosIdx !== null && (
          <g>
            <line x1={chart.x(chart.oosIdx)} x2={chart.x(chart.oosIdx)} y1={chart.P.t}
              y2={chart.H - chart.P.b} className="split-line" />
            <text x={chart.x(chart.oosIdx) + 5} y={chart.P.t + 11} className="split-label">OOS</text>
          </g>
        )}
        <text x={chart.P.l} y={chart.H - 7} className="axis">{data[0].ts.slice(0, 10)}</text>
        <text x={chart.W - chart.P.r} y={chart.H - 7} textAnchor="end" className="axis">
          {data[data.length - 1].ts.slice(0, 10)}
        </text>
      </svg>
    </div>
  );
}

/* Replacing earlier banks deletes rows, so the switch names what it removes
   instead of the server silently wiping a group on every start. */
export function ReplaceBanks({ group, sourceRunId, value, onChange }: {
  group: string; sourceRunId?: string | null;
  value: boolean; onChange: (v: boolean) => void;
}) {
  const [count, setCount] = useState<number | null>(null);

  useEffect(() => {
    let alive = true;
    api.get<BankInfo[]>(`/api/banks?group=${encodeURIComponent(group)}`)
      .then((list) => {
        if (!alive) return;
        setCount(list.filter((b) => !sourceRunId || b.source_run_id === sourceRunId).length);
      })
      .catch(() => { if (alive) setCount(null); });
    return () => { alive = false; };
  }, [group, sourceRunId]);

  return (
    <label className="inline-check">
      <input type="checkbox" checked={value} onChange={(e) => onChange(e.target.checked)} />
      <span>
        Replace earlier banks
        {count ? <span className="muted"> (deletes {count})</span> : null}
      </span>
    </label>
  );
}

/* Every databank with a delete action, used where a run or the stress
   pipeline writes its output (generation and validation). */
export function BankList({ title = "Databanks", subtitle }: {
  title?: string; subtitle?: string;
}) {
  const [banks, setBanks] = useState<BankInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    try { setBanks(await api.get<BankInfo[]>("/api/banks")); }
    catch (e) { setError(String(e)); }
  }, []);

  useEffect(() => { load(); }, [load]);

  async function remove(bank: BankInfo) {
    if (!window.confirm(`Delete databank ${bank.bank_id} (${bank.count} strategies)?`)) return;
    setBusy(bank.bank_id); setError(null);
    try {
      const r = await fetch(`/api/banks/${encodeURIComponent(bank.bank_id)}`,
        { method: "DELETE" });
      if (!r.ok) throw new Error(await r.text());
      await load();
    } catch (e) { setError(String(e)); }
    setBusy(null);
  }

  return (
    <Section title={title} subtitle={subtitle}>
      <ErrorBox error={error} />
      {banks.length === 0 ? (
        <div className="empty small">No databanks yet.</div>
      ) : (
        <table className="table">
          <thead><tr><th>Databank</th><th>Name</th><th>Group</th>
            <th className="num">Strategies</th><th>Created</th><th /></tr></thead>
          <tbody>
            {banks.map((b) => (
              <tr key={b.bank_id}>
                <td className="mono">{b.bank_id}</td>
                <td>{b.name}</td>
                <td>{b.group || "—"}</td>
                <td className="num">{b.count}</td>
                <td className="mono">{String(b.created_at || "").slice(0, 10)}</td>
                <td>
                  <button className="btn tiny danger" disabled={busy === b.bank_id}
                    onClick={() => remove(b)}>
                    {busy === b.bank_id ? "Deleting…" : "Delete"}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Section>
  );
}

/* ---------------------------------------------------------- symbol data cards */
const DATA_TIMEFRAMES = ["M5", "M15", "M30", "H1", "H4", "D1"];

export function SymbolStatCards({ info }: { info: SymbolInfo }) {
  return (
    <div className="stat-grid">
      <div className="stat"><span className="stat-label">Bars</span><span className="stat-value">{info.rows.toLocaleString()}</span><span className="stat-sub">M1</span></div>
      <div className="stat"><span className="stat-label">Start</span><span className="stat-value small">{info.start_ts}</span></div>
      <div className="stat"><span className="stat-label">End</span><span className="stat-value small">{info.end_ts}</span></div>
      <div className="stat"><span className="stat-label">Timezone</span><span className="stat-value small">{info.tz_assumed}</span><span className="stat-sub">{info.quality?.inferred_tz}</span></div>
    </div>
  );
}

export function SymbolTimeframeCards({ info, onBuild, buildingTf }: {
  info: SymbolInfo; onBuild?: (tf: string) => void; buildingTf?: boolean;
}) {
  return (
    <div className="tf-grid">
      <div className="tf-card built">
        <div className="tf-name">M1</div>
        <div className="tf-meta">{info.rows.toLocaleString()} bars</div>
        <Badge tone="good">base</Badge>
      </div>
      {DATA_TIMEFRAMES.map((tf) => {
        const cache = (info.bar_caches || []).find((b) => b.timeframe === tf);
        return (
          <div key={tf} className={`tf-card ${cache ? "built" : ""}`}>
            <div className="tf-name">{tf}</div>
            <div className="tf-meta">{cache ? `${cache.rows.toLocaleString()} bars` : "not built"}</div>
            {onBuild
              ? <button className="btn tiny" onClick={() => onBuild(tf)} disabled={buildingTf}>
                  {cache ? "Rebuild" : "Build"}
                </button>
              : <Badge tone={cache ? "good" : "neutral"}>{cache ? "built" : "not built"}</Badge>}
          </div>
        );
      })}
    </div>
  );
}

/* ------------------------------------------------------------------ tables */
export type Column<T> = {
  key: string;
  label?: React.ReactNode;
  className?: string;
  render?: (row: T, index: number) => React.ReactNode;
};

function cellValue<T>(row: T, key: string): React.ReactNode {
  const value = (row as Record<string, unknown>)[key];
  return value === null || value === undefined ? "—" : (value as React.ReactNode);
}

/* One table for the list pages: columns describe the cells, the component owns
   the empty and loading states. */
export function DataTable<T>({ columns, rows, rowKey, loading, loadingText, empty }: {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => React.Key;
  loading?: boolean;
  loadingText?: string;
  empty?: React.ReactNode;
}) {
  if (loading) return <Loading what={loadingText} />;
  if (!rows.length) {
    return empty === undefined
      ? <div className="empty small">Nothing to show yet.</div>
      : <>{empty}</>;
  }
  return (
    <table className="table">
      <thead>
        <tr>
          {columns.map((c) => <th key={c.key} className={c.className}>{c.label}</th>)}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, i) => (
          <tr key={rowKey(row, i)}>
            {columns.map((c) => (
              <td key={c.key} className={c.className}>
                {c.render ? c.render(row, i) : cellValue(row, c.key)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
