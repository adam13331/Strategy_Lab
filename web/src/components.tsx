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
export type EquityPoint = { ts: string; equity?: number; [key: string]: any };
export type ChartSeries = {
  key: string; label: string; color?: string; dashed?: boolean;
};

const DEFAULT_SERIES: ChartSeries[] = [
  { key: "equity", label: "Equity", color: "#d3d9db" },
];

const fmtEquity = (v: number) => Number(v).toLocaleString(undefined, {
  minimumFractionDigits: 2, maximumFractionDigits: 2,
});

/* Interactive equity chart: wheel zoom, drag pan, double-click reset, and a
   hover crosshair with the exact date and value(s) under the cursor. */
export function LineChart({ data, splitTs, height = 260, label = "Equity curve",
  series, valueFormat }: {
  data: EquityPoint[]; splitTs?: string; height?: number; label?: string;
  series?: ChartSeries[]; valueFormat?: (v: number) => string;
}) {
  const lines = useMemo<ChartSeries[]>(() =>
    series && series.length ? series : DEFAULT_SERIES, [series]);
  const formatValue = valueFormat || fmtEquity;
  const W = 1000, P = { l: 64, r: 16, t: 18, b: 26 };
  const wrapRef = React.useRef<HTMLDivElement | null>(null);
  const svgRef = React.useRef<SVGSVGElement | null>(null);
  const dragRef = React.useRef<{ startX: number; lo: number; hi: number } | null>(null);
  const [view, setView] = React.useState({ lo: 0, hi: 1 });
  const [hover, setHover] = React.useState<{ index: number; x: number; y: number } | null>(null);
  const dataKey = `${data.length}:${data[0]?.ts ?? ""}:${data[data.length - 1]?.ts ?? ""}:${splitTs ?? ""}`;

  React.useEffect(() => { setView({ lo: 0, hi: 1 }); setHover(null); }, [dataKey]);

  const chart = useMemo(() => {
    if (!data.length) return null;
    const n = data.length, maxIndex = Math.max(0, n - 1);
    let lo = Math.max(0, Math.min(0.999, view.lo));
    let hi = Math.min(1, Math.max(lo + 1e-4, view.hi));
    if (hi > 1) { hi = 1; lo = Math.max(0, Math.min(lo, hi - 1e-4)); }
    const i0 = Math.max(0, Math.floor(lo * maxIndex));
    let i1 = Math.min(maxIndex, Math.ceil(hi * maxIndex));
    if (i1 <= i0) i1 = Math.min(maxIndex, i0 + 1);
    const span = Math.max(1, i1 - i0);
    const maxPts = 1200;
    const stride = Math.max(1, Math.ceil((i1 - i0 + 1) / maxPts));
    const pts: { idx: number; row: EquityPoint }[] = [];
    for (let i = i0; i <= i1; i += stride) pts.push({ idx: i, row: data[i] });
    if (pts[pts.length - 1]?.idx !== i1) pts.push({ idx: i1, row: data[i1] });
    const values: number[] = [];
    for (let i = i0; i <= i1; i += stride) {
      for (const s of lines) {
        const v = Number(data[i]?.[s.key]);
        if (Number.isFinite(v)) values.push(v);
      }
    }
    if (!values.length) return null;
    let yLo = Math.min(...values), yHi = Math.max(...values);
    const pad = (yHi - yLo) * 0.08 || Math.max(1, Math.abs(yHi) * 0.01);
    yLo -= pad; yHi += pad;
    const H = height;
    const xOf = (idx: number) => P.l + ((idx - i0) / span) * (W - P.l - P.r);
    const yOf = (v: number) => P.t + (1 - (v - yLo) / Math.max(1e-9, yHi - yLo)) * (H - P.t - P.b);
    const paths = lines.map((s) => {
      let started = false;
      const seg: string[] = [];
      for (const p of pts) {
        const v = Number(p.row[s.key]);
        if (!Number.isFinite(v)) { started = false; continue; }
        seg.push(`${started ? "L" : "M"}${xOf(p.idx).toFixed(1)},${yOf(v).toFixed(1)}`);
        started = true;
      }
      return { series: s, path: seg.join(" ") };
    });
    let area = "";
    if (lines.length === 1) {
      const s = lines[0];
      const seg: string[] = [];
      for (const p of pts) {
        const v = Number(p.row[s.key]);
        if (!Number.isFinite(v)) continue;
        seg.push(`${seg.length ? "L" : "M"}${xOf(p.idx).toFixed(1)},${yOf(v).toFixed(1)}`);
      }
      if (seg.length) {
        area = `${seg.join(" ")} L${xOf(pts[pts.length - 1].idx).toFixed(1)},${H - P.b} L${xOf(pts[0].idx).toFixed(1)},${H - P.b} Z`;
      }
    }
    const oosFound = splitTs ? data.findIndex((d) => String(d.ts) >= String(splitTs)) : -1;
    const oosIdx = oosFound > 0 ? oosFound : -1;
    const bands: { x0: number; x1: number; cls: string; name: string }[] = [];
    const xSplit = oosIdx > 0 ? xOf(Math.min(i1, Math.max(i0, oosIdx))) : xOf(i1);
    bands.push({ x0: xOf(i0), x1: Math.max(xOf(i0), xSplit), cls: "band-is", name: "IS" });
    if (oosIdx > 0 && oosIdx < i1) {
      bands.push({ x0: xOf(Math.max(i0, oosIdx)), x1: xOf(i1), cls: "band-oos", name: "OOS" });
    }
    const grid = [0, 0.25, 0.5, 0.75, 1].map((f) => ({
      y: yOf(yLo + (yHi - yLo) * f), v: yLo + (yHi - yLo) * f,
    }));
    return { W, H, P, pts, paths, area, grid, bands, oosIdx, i0, i1, xOf, yOf };
  }, [data, view, height, splitTs, lines]);

  React.useEffect(() => {
    const el = svgRef.current;
    if (!el || !data.length) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      if (!rect.width) return;
      const xView = ((e.clientX - rect.left) / rect.width) * W;
      const t = Math.max(0, Math.min(1, (xView - P.l) / (W - P.l - P.r)));
      setView((cur) => {
        const lo = Math.max(0, Math.min(1, cur.lo));
        const hi = Math.max(lo + 1e-4, Math.min(1, cur.hi));
        const span = hi - lo;
        const minSpan = Math.min(1, 4 / Math.max(2, data.length));
        const factor = e.deltaY < 0 ? 0.8 : 1.25;
        const newSpan = Math.max(minSpan, Math.min(1, span * factor));
        const anchor = lo + t * span;
        let newLo = anchor - t * newSpan;
        let newHi = newLo + newSpan;
        if (newLo < 0) { newLo = 0; newHi = newSpan; }
        if (newHi > 1) { newHi = 1; newLo = 1 - newSpan; }
        return { lo: newLo, hi: newHi };
      });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [data.length]);

  const localPos = (clientX: number, clientY: number) => {
    const wrap = wrapRef.current;
    if (!wrap) return { x: 0, y: 0 };
    const rect = wrap.getBoundingClientRect();
    return { x: clientX - rect.left, y: clientY - rect.top };
  };
  function zoomBy(factor: number) {
    setView((cur) => {
      const span = Math.max(1e-4, cur.hi - cur.lo);
      const minSpan = Math.min(1, 4 / Math.max(2, data.length));
      const newSpan = Math.max(minSpan, Math.min(1, span * factor));
      const center = (cur.lo + cur.hi) / 2;
      let lo = center - newSpan / 2, hi = center + newSpan / 2;
      if (lo < 0) { lo = 0; hi = newSpan; }
      if (hi > 1) { hi = 1; lo = 1 - newSpan; }
      return { lo, hi };
    });
  }
  function onPointerMove(e: React.PointerEvent<SVGSVGElement>) {
    const svg = svgRef.current;
    if (!svg || !chart) return;
    const rect = svg.getBoundingClientRect();
    if (!rect.width) return;
    const drag = dragRef.current;
    if (drag) {
      const dx = e.clientX - drag.startX;
      const span = drag.hi - drag.lo;
      const plotPx = rect.width * (W - P.l - P.r) / W;
      const shift = -(dx / Math.max(1, plotPx)) * span;
      let lo = drag.lo + shift, hi = drag.hi + shift;
      if (lo < 0) { lo = 0; hi = span; }
      if (hi > 1) { hi = 1; lo = 1 - span; }
      setView({ lo, hi });
      return;
    }
    const xView = ((e.clientX - rect.left) / rect.width) * W;
    const t = Math.max(0, Math.min(1, (xView - P.l) / (W - P.l - P.r)));
    const idx = Math.round(chart.i0 + t * (chart.i1 - chart.i0));
    const pos = localPos(e.clientX, e.clientY);
    setHover({ index: Math.max(chart.i0, Math.min(chart.i1, idx)), x: pos.x, y: pos.y });
  }
  function onPointerDown(e: React.PointerEvent<SVGSVGElement>) {
    const svg = svgRef.current;
    if (!svg) return;
    try { svg.setPointerCapture(e.pointerId); } catch { /* ignore */ }
    dragRef.current = { startX: e.clientX, lo: view.lo, hi: view.hi };
  }
  function endDrag(e: React.PointerEvent<SVGSVGElement>) {
    dragRef.current = null;
    const svg = svgRef.current;
    if (svg) { try { svg.releasePointerCapture(e.pointerId); } catch { /* ignore */ } }
  }

  if (!chart) return <div className="empty-chart">No equity data</div>;
  const hoverRow = hover ? data[hover.index] : null;
  const hoverX = hover ? chart.xOf(hover.index) : 0;
  const zoomed = view.lo > 1e-6 || view.hi < 1 - 1e-6;
  const wrapWidth = wrapRef.current?.clientWidth ?? 320;
  return (
    <div className="chart" ref={wrapRef}>
      {lines.length > 1 && (
        <div className="chart-legend">
          {lines.map((s) => (
            <span key={s.key}>
              <b style={{ color: s.color || "#d3d9db" }}>{s.dashed ? "--" : "—"}</b>{" "}{s.label}
            </span>
          ))}
        </div>
      )}
      <div className="chart-tools">
        <button type="button" onClick={() => zoomBy(0.7)} title="Zoom in" aria-label="Zoom in">+</button>
        <button type="button" onClick={() => zoomBy(1.4)} title="Zoom out" aria-label="Zoom out">−</button>
        <button type="button" onClick={() => setView({ lo: 0, hi: 1 })} disabled={!zoomed}
          title="Reset zoom">Reset</button>
      </div>
      <svg ref={svgRef} viewBox={`0 0 ${chart.W} ${chart.H}`} role="img" aria-label={label}
        onPointerMove={onPointerMove} onPointerDown={onPointerDown}
        onPointerUp={endDrag} onPointerCancel={endDrag}
        onPointerLeave={() => { if (!dragRef.current) setHover(null); }}
        onDoubleClick={() => setView({ lo: 0, hi: 1 })}>
        {chart.bands.map((b) => (
          <rect key={b.name} x={b.x0} y={chart.P.t}
            width={Math.max(0, b.x1 - b.x0)} height={chart.H - chart.P.t - chart.P.b}
            className={b.cls} />
        ))}
        {chart.grid.map((g, i) => (
          <g key={i}>
            <line x1={chart.P.l} x2={chart.W - chart.P.r} y1={g.y} y2={g.y} className="grid-line" />
            <text x={chart.P.l - 8} y={g.y + 3.5} textAnchor="end" className="axis">
              {g.v.toLocaleString(undefined, { maximumFractionDigits: 0 })}
            </text>
          </g>
        ))}
        {chart.area && <path d={chart.area} className="eq-area" />}
        {chart.paths.map(({ series: s, path }) => path && (
          <path key={s.key} d={path} fill="none"
            className={lines.length === 1 ? "eq-line" : undefined}
            stroke={lines.length === 1 ? undefined : (s.color || "#d3d9db")}
            strokeWidth={1.6} strokeLinejoin="round"
            strokeDasharray={s.dashed ? "4 3" : undefined} />
        ))}
        {chart.oosIdx > 0 && chart.oosIdx >= chart.i0 && chart.oosIdx <= chart.i1 && (
          <g>
            <line x1={chart.xOf(chart.oosIdx)} x2={chart.xOf(chart.oosIdx)}
              y1={chart.P.t} y2={chart.H - chart.P.b} className="split-line" />
            <text x={chart.xOf(chart.oosIdx) + 5} y={chart.P.t + 11}
              className="split-label">OOS</text>
          </g>
        )}
        {hover && hoverRow && (
          <g pointerEvents="none">
            <line x1={hoverX} x2={hoverX} y1={chart.P.t}
              y2={chart.H - chart.P.b} className="chart-crosshair" />
            {lines.map((s) => {
              const v = Number(hoverRow[s.key]);
              if (!Number.isFinite(v)) return null;
              return (
                <circle key={s.key} cx={hoverX} cy={chart.yOf(v)} r={3.5}
                  fill={s.color || "#d3d9db"} stroke="#0d1112" strokeWidth={1} />
              );
            })}
          </g>
        )}
        <text x={chart.P.l} y={chart.H - 7} className="axis">
          {String(data[chart.i0]?.ts ?? "").slice(0, 10)}
        </text>
        <text x={chart.W - chart.P.r} y={chart.H - 7} textAnchor="end" className="axis">
          {String(data[chart.i1]?.ts ?? "").slice(0, 10)}
        </text>
      </svg>
      {hover && hoverRow && (
        <div className="chart-tooltip" style={{
          left: Math.max(8, Math.min(hover.x + 14, wrapWidth - 170)),
          top: Math.max(8, hover.y - 12),
        }}>
          <div className="tt-date">{String(hoverRow.ts)}</div>
          {lines.map((s) => {
            const v = Number(hoverRow[s.key]);
            return (
              <div className="tt-row" key={s.key}>
                <span style={{ color: s.color || "#d3d9db" }}>{s.label}</span>
                <b>{Number.isFinite(v) ? formatValue(v) : "—"}</b>
              </div>
            );
          })}
        </div>
      )}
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

/* ------------------------------------------------------------------ monthly heatmap */
function parseMonth(ts: string): { year: number; month: number } | null {
  const text = String(ts ?? "");
  const m = text.match(/^(\d{4})-(\d{1,2})/);
  if (m) {
    const year = Number(m[1]);
    const month = Number(m[2]);
    if (year > 1900 && month >= 1 && month <= 12) return { year, month };
  }
  const d = new Date(text);
  if (Number.isNaN(d.getTime())) return null;
  return { year: d.getFullYear(), month: d.getMonth() + 1 };
}

export function MonthlyHeatmap({ equity, label }: {
  equity: { ts: string; value?: number; equity?: number }[];
  label?: string;
}) {
  const data = React.useMemo(() => {
    const pts = (Array.isArray(equity) ? equity : []).map((e) => {
      const month = parseMonth(e?.ts);
      const raw = e?.value ?? e?.equity;
      const v = Number(raw);
      return month && Number.isFinite(v) ? { year: month.year, month: month.month, v } : null;
    }).filter((p): p is { year: number; month: number; v: number } => p !== null);
    pts.sort((a, b) => (a.year - b.year) || (a.month - b.month));
    // last value per month
    const monthEnd: Record<string, number> = {};
    for (const p of pts) {
      const key = `${p.year}-${String(p.month).padStart(2, "0")}`;
      monthEnd[key] = p.v;
    }
    const keys = Object.keys(monthEnd).sort();
    // compute month-over-month pct
    const rets: Record<string, number> = {};
    for (let i = 1; i < keys.length; i++) {
      const prev = monthEnd[keys[i - 1]];
      const cur = monthEnd[keys[i]];
      if (prev !== 0) rets[keys[i]] = ((cur - prev) / Math.abs(prev)) * 100;
    }
    // group by year
    const years = new Set(keys.map((k) => k.slice(0, 4)));
    const grid: Record<string, Record<number, number | null>> = {};
    for (const y of years) grid[y] = {};
    for (const k of keys) {
      const y = k.slice(0, 4);
      const m = Number(k.slice(5, 7)) - 1;
      grid[y][m] = rets[k] ?? null;
    }
    // compound the displayed monthly returns for each year
    const yearGrowth: Record<string, number | null> = {};
    for (const y of years) {
      let growth = 1;
      let any = false;
      for (let mi = 0; mi < 12; mi++) {
        const v = grid[y][mi];
        if (v !== null && v !== undefined) {
          growth *= 1 + v / 100;
          any = true;
        }
      }
      yearGrowth[y] = any ? (growth - 1) * 100 : null;
    }
    return { grid, years: [...years].sort(), yearGrowth };
  }, [equity]);

  const months = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];

  function color(v: number | null) {
    if (v === null) return "transparent";
    const mag = Math.min(Math.abs(v), 10);
    const alpha = 0.15 + (mag / 10) * 0.6;
    return v >= 0 ? `rgba(90, 170, 120, ${alpha})` : `rgba(200, 90, 90, ${alpha})`;
  }

  const cell = (v: number | null) => v === null
    ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(1)}%`;

  if (!data.years.length) return <div className="empty-chart">No monthly data</div>;
  return (
    <div style={{ overflowX: "auto" }}>
      {label && <div className="small muted" style={{ marginBottom: 6 }}>{label}</div>}
      <table className="table" style={{ fontSize: 11 }}>
        <thead>
          <tr><th>Year</th>{months.map((m) => <th key={m}>{m}</th>)}<th>Year %</th></tr>
        </thead>
        <tbody>
          {data.years.map((y) => (
            <tr key={y}>
              <td className="mono">{y}</td>
              {months.map((_, mi) => {
                const v = data.grid[y][mi];
                return (
                  <td key={mi} style={{ background: color(v), textAlign: "center" }} className="mono">
                    {cell(v)}
                  </td>
                );
              })}
              <td style={{ background: color(data.yearGrowth[y]), textAlign: "center", fontWeight: 600 }} className="mono">
                {cell(data.yearGrowth[y])}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* Shows a readable message when a screen throws during render, so the app
   does not go blank and the user can retry or move to another page. */
export class ErrorBoundary extends React.Component<
  { children: React.ReactNode; title?: string },
  { error: Error | null }
> {
  constructor(props: { children: React.ReactNode; title?: string }) {
    super(props);
    this.state = { error: null };
  }
  static getDerivedStateFromError(error: Error) { return { error }; }
  render() {
    if (this.state.error) {
      return (
        <div className="callout">
          <b>{this.props.title || "Something went wrong on this screen."}</b>{" "}
          <span className="muted mono">{String(this.state.error?.message || this.state.error)}</span>
          <button className="btn small" style={{ marginLeft: 12 }}
            onClick={() => this.setState({ error: null })}>Try again</button>
        </div>
      );
    }
    return this.props.children;
  }
}
