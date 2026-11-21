import React, { useMemo, useState } from "react";
import { Badge, Icon, Toggle } from "../components";
import type { Config, IndicatorDef } from "../types";

export function IndicatorsPanel({ config, setConfig, catalogue }: {
  config: Config; setConfig: (c: Config) => void; catalogue: IndicatorDef[];
}) {
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("All");
  const [periodMin, setPeriodMin] = useState(7);
  const [periodMax, setPeriodMax] = useState(21);
  const [periodStep, setPeriodStep] = useState(2);
  const [exporting, setExporting] = useState(false);
  const cats = useMemo(() => ["All", ...Array.from(new Set(catalogue.map((c) => c.category)))], [catalogue]);
  const filtered = catalogue.filter((i) =>
    (cat === "All" || i.category === cat) &&
    (i.label.toLowerCase().includes(q.toLowerCase()) || i.id.includes(q.toLowerCase()) ||
      i.category.toLowerCase().includes(q.toLowerCase())));
  const enabled = catalogue.filter((i) => config.indicators[i.id]?.enabled).length;

  const update = (fn: (c: Config) => void) => {
    const c = structuredClone(config); fn(c); setConfig(c);
  };
  const all = (on: boolean) => update((c) => {
    for (const i of catalogue) {
      if (c.indicators[i.id]) c.indicators[i.id].enabled = on;
    }
  });

  function applyPeriods(min: number, max: number, step: number) {
    update((c) => {
      for (const ind of catalogue) {
        const st = c.indicators[ind.id];
        if (!st) continue;
        for (const p of ind.params) {
          if (p.choices?.length) continue;
          if (!p.integer) continue;
          if (st.params[p.name]) st.params[p.name] = { min, max, step };
        }
      }
    });
  }

  async function exportIndicators() {
    setExporting(true);
    try {
      const r = await fetch("/api/indicators/export");
      if (!r.ok) throw new Error(await r.text());
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = "SQX_indicators.zip";
      document.body.appendChild(a); a.click(); a.remove();
      URL.revokeObjectURL(url);
    } finally { setExporting(false); }
  }

  return (
    <>
      <div className="toolbar">
        <input className="search" placeholder="Search indicators" value={q}
          onChange={(e) => setQ(e.target.value)} />
        <div className="chips">
          {cats.map((c) => (
            <button key={c} className={`chip ${cat === c ? "active" : ""}`}
              aria-pressed={cat === c} onClick={() => setCat(c)}>{c}</button>
          ))}
        </div>
        <div className="toolbar-right">
          <Badge tone={enabled ? "accent" : "warn"}>{enabled} / {catalogue.length}</Badge>
          <button className="btn tiny" onClick={() => all(true)}>Enable all</button>
          <button className="btn tiny" onClick={() => all(false)}>Disable all</button>
          <button className="btn tiny" onClick={exportIndicators} disabled={exporting}>
            <Icon name="download" size={14} />{exporting ? "Exporting…" : "Export for SQX"}
          </button>
        </div>
      </div>

      <div className="section">
        <div className="section-head">
          <div>
            <h2>Integer periods</h2>
            <p>One range and step for every indicator's integer parameters. Non-integer parameters keep their defaults.</p>
          </div>
        </div>
        <div className="form-grid">
          <label className="field">
            <span className="field-label">Min</span>
            <input type="number" value={periodMin}
              onChange={(e) => {
                const v = Number(e.target.value);
                setPeriodMin(v); applyPeriods(v, periodMax, periodStep);
              }} />
          </label>
          <label className="field">
            <span className="field-label">Max</span>
            <input type="number" value={periodMax}
              onChange={(e) => {
                const v = Number(e.target.value);
                setPeriodMax(v); applyPeriods(periodMin, v, periodStep);
              }} />
          </label>
          <label className="field">
            <span className="field-label">Step</span>
            <input type="number" value={periodStep}
              onChange={(e) => {
                const v = Number(e.target.value);
                setPeriodStep(v); applyPeriods(periodMin, periodMax, v);
              }} />
          </label>
        </div>
      </div>

      <div className="indicator-grid">
        {filtered.map((ind) => {
          const st = config.indicators[ind.id];
          if (!st) return null;
          return (
            <div className={`ind-card ${st.enabled ? "" : "off"}`} key={ind.id}>
              <div className="ind-head">
                <div>
                  <div className="ind-title">{ind.label}<Badge>{ind.category}</Badge>
                    {ind.needs_volume && <Badge tone="warn">volume</Badge>}
                  </div>
                  <p>{ind.description}</p>
                </div>
                <Toggle value={st.enabled} onChange={(v) => update((c) => {
                  c.indicators[ind.id].enabled = v;
                })} />
              </div>
              <div className="ind-outputs">
                {ind.outputs.map((o) => (
                  <span key={o.key} className="out-chip">
                    {o.label}<em>{o.kind}</em>
                    {o.levels.length > 0 && <small>{o.levels.join(" / ")}</small>}
                  </span>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </>
  );
}
