import React, { useMemo, useState } from "react";
import { Badge, Toggle } from "../components";
import type { Config, IndicatorDef } from "../types";

/* Every non-choice/text parameter gets the full range the indicator allows
   (catalogue min..max) when the indicator is selected. */
function fullParamRange(ind: IndicatorDef) {
  const params: Record<string, { min: number; max: number; step: number;
    mode?: "random"; value?: number | null }> = {};
  for (const p of ind.params) {
    if (p.choices?.length || p.text) continue;
    params[p.name] = { min: p.min, max: p.max, step: p.step,
      mode: "random", value: null };
  }
  return params;
}

export function IndicatorsPanel({ config, setConfig, catalogue }: {
  config: Config; setConfig: (c: Config) => void; catalogue: IndicatorDef[];
}) {
  const [q, setQ] = useState("");
  const [cat, setCat] = useState("All");
  const cats = useMemo(() => ["All", ...Array.from(new Set(catalogue.map((c) => c.category)))], [catalogue]);
  const filtered = catalogue.filter((i) =>
    (cat === "All" || i.category === cat) &&
    (i.label.toLowerCase().includes(q.toLowerCase()) || i.id.includes(q.toLowerCase()) ||
      i.category.toLowerCase().includes(q.toLowerCase())));
  const enabled = catalogue.filter((i) => config.indicators[i.id]?.enabled).length;

  const update = (fn: (c: Config) => void) => {
    const c = structuredClone(config); fn(c); setConfig(c);
  };
  const makeSetting = (c: Config, id: string) => {
    if (!c.indicators[id]) c.indicators[id] = { enabled: false, params: {} };
    return c.indicators[id];
  };
  const all = (on: boolean) => update((c) => {
    for (const i of catalogue) {
      const st = makeSetting(c, i.id);
      st.enabled = on;
      if (on) st.params = fullParamRange(i);
    }
  });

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
        </div>
      </div>

      <div className="indicator-grid">
        {filtered.map((ind) => {
          const on = !!config.indicators[ind.id]?.enabled;
          return (
            <div className={`ind-card ${on ? "" : "off"}`} key={ind.id}>
              <div className="ind-head">
                <div>
                  <div className="ind-title">{ind.label}<Badge>{ind.category}</Badge>
                    {ind.needs_volume && <Badge tone="warn">volume</Badge>}
                  </div>
                  <p>{ind.description}</p>
                </div>
                <Toggle value={on} onChange={(v) => update((c) => {
                  const setting = makeSetting(c, ind.id);
                  setting.enabled = v;
                  if (v) setting.params = fullParamRange(ind);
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
