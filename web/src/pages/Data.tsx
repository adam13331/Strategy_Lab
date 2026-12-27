import React, { useCallback, useEffect, useState } from "react";
import { api, fmt } from "../api";
import { Badge, ErrorBox, Field, Num, Section, Loading, SymbolStatCards, SymbolTimeframeCards } from "../components";
import type { CsvFile, InstrumentInfo, SymbolInfo } from "../types";
const DAYS: [string, string][] = [
  ["0", "Monday"], ["1", "Tuesday"], ["2", "Wednesday"],
  ["3", "Thursday"], ["4", "Friday"], ["5", "Saturday"], ["6", "Sunday"],
];

function hoursFromInstrument(inst: InstrumentInfo | null): Record<string, string> {
  const mh = inst?.market_hours;
  const out: Record<string, string> = {};
  for (const [day] of DAYS) out[day] = mh ? (mh[day] ?? "") : "00:00-24:00";
  return out;
}

function fmtBytes(n: number) {
  if (n >= 1 << 30) return `${(n / (1 << 30)).toFixed(1)} GB`;
  if (n >= 1 << 20) return `${(n / (1 << 20)).toFixed(1)} MB`;
  if (n >= 1 << 10) return `${(n / (1 << 10)).toFixed(1)} KB`;
  return `${n} B`;
}

export function DataPage({ symbols, refresh }: {
  symbols: SymbolInfo[]; refresh: () => Promise<void>;
}) {
  const [path, setPath] = useState("");
  const [symbol, setSymbol] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(symbols[0]?.symbol || null);
  const [files, setFiles] = useState<CsvFile[]>([]);
  const [folder, setFolder] = useState("");
  const [scanning, setScanning] = useState(false);
  const [filesLoaded, setFilesLoaded] = useState(false);
  const [importing, setImporting] = useState<string | null>(null);
  const [instrument, setInstrument] = useState<InstrumentInfo | null>(null);
  const [hours, setHours] = useState<Record<string, string>>({});
  const [savingInstrument, setSavingInstrument] = useState(false);
  const recognized = new Set(files.map((f) => f.symbol).filter((s): s is string => !!s));
  const visibleSymbols = symbols.filter((s) => recognized.has(s.symbol));
  const info = visibleSymbols.find((s) => s.symbol === selected) || visibleSymbols[0] || null;

  useEffect(() => {
    const inst = info?.instrument ?? null;
    setInstrument(inst);
    setHours(hoursFromInstrument(inst));
    // reset only when the selected symbol changes, not on every refresh
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [info?.symbol]);

  const loadFiles = useCallback(async () => {
    setScanning(true);
    try {
      const r = await api.get<{ folder: string; files: CsvFile[] }>("/api/data/files");
      setFolder(r.folder);
      setFiles(r.files);
    } catch (e) { setError(String(e)); }
    setScanning(false);
    setFilesLoaded(true);
  }, []);

  useEffect(() => { loadFiles(); }, [loadFiles]);

  async function importFile(file: CsvFile) {
    setImporting(file.name); setError(null); setMessage(null);
    try {
      const r = await api.post<any>("/api/data/import", { path: file.path, symbol: null });
      setMessage(`Imported ${r.symbol} from ${file.name}: ${r.rows.toLocaleString()} bars`);
      await Promise.all([refresh(), loadFiles()]);
      setSelected(r.symbol);
    } catch (e) { setError(String(e)); }
    setImporting(null);
  }

  async function importNew() {
    const pending = files.filter((f) => !f.imported && f.symbol);
    if (!pending.length) return;
    setBusy(true); setError(null); setMessage(null);
    const done: string[] = [];
    try {
      for (const file of pending) {
        setImporting(file.name);
        const r = await api.post<any>("/api/data/import", { path: file.path, symbol: null });
        done.push(r.symbol);
      }
      setMessage(`Imported ${done.length} file${done.length === 1 ? "" : "s"}: ${done.join(", ")}`);
      await Promise.all([refresh(), loadFiles()]);
      if (done.length) setSelected(done[done.length - 1]);
    } catch (e) { setError(String(e)); }
    setImporting(null);
    setBusy(false);
  }

  async function doImport() {
    setBusy(true); setError(null); setMessage(null);
    try {
      const r = await api.post<any>("/api/data/import", { path, symbol: symbol || null });
      setMessage(`Imported ${r.symbol}: ${r.rows.toLocaleString()} bars`);
      await Promise.all([refresh(), loadFiles()]);
      setSelected(r.symbol);
    } catch (e) { setError(String(e)); }
    setBusy(false);
  }

  async function doResample(tf: string) {
    if (!info) return;
    setBusy(true); setError(null); setMessage(null);
    try {
      const r = await api.post<any>("/api/data/resample", {
        symbol: info.symbol, timeframes: [tf],
      });
      setMessage(`${info.symbol} ${tf}: ${r[0].rows.toLocaleString()} bars`);
      await refresh();
    } catch (e) { setError(String(e)); }
    setBusy(false);
  }

  async function saveInstrument() {
    if (!info || !instrument) return;
    setSavingInstrument(true); setError(null); setMessage(null);
    try {
      const r = await api.put<InstrumentInfo>(`/api/instruments/${info.symbol}`, {
        contract_size: instrument.contract_size,
        pip_size: instrument.pip_size,
        tick_size: instrument.tick_size,
        digits: instrument.digits,
        min_lot: instrument.min_lot,
        lot_step: instrument.lot_step,
        commission_per_lot: instrument.commission_per_lot,
        spread_pips: instrument.spread_pips,
        slippage_pips: instrument.slippage_pips,
        swap_long_per_lot: instrument.swap_long_per_lot ?? 0,
        swap_short_per_lot: instrument.swap_short_per_lot ?? 0,
        swap_triple_day: instrument.swap_triple_day ?? 2,
        quote_currency: instrument.quote_currency,
        account_currency: instrument.account_currency,
        conversion: instrument.conversion,
        conversion_rate: instrument.conversion_rate,
        market_hours: hours,
      });
      setInstrument(r);
      setHours(hoursFromInstrument(r));
      setMessage(`Saved ${info.symbol} instrument economics`);
      await refresh();
    } catch (e) { setError(String(e)); }
    setSavingInstrument(false);
  }

  async function importMt5Spec(file: File) {
    if (!info) return;
    setSavingInstrument(true); setError(null); setMessage(null);
    try {
      const buf = await file.arrayBuffer();
      let text = new TextDecoder("utf-16le").decode(buf);
      if (text.charCodeAt(0) === 0xFEFF) text = text.slice(1);
      let spec: any;
      try {
        spec = JSON.parse(text);
      } catch {
        const utf8 = new TextDecoder("utf-8").decode(buf).replace(/^﻿/, "");
        spec = JSON.parse(utf8);
      }
      const r = await api.post<InstrumentInfo>("/api/instruments/import-spec", {
        symbol: info.symbol, spec,
      });
      setInstrument(r);
      setHours(hoursFromInstrument(r));
      setMessage(`Imported MT5 specification for ${info.symbol}`);
      await refresh();
    } catch (e) { setError(String(e)); }
    setSavingInstrument(false);
  }

  const built = new Set((info?.bar_caches || []).map((b) => b.timeframe));
  const newCount = files.filter((f) => !f.imported && f.symbol).length;

  return (
    <div className="page">
      <header className="page-head">
        <div><h1>Data</h1><p>Ingest broker CSVs, normalize them to Parquet and build resampled series.</p></div>
        <Badge tone="accent">{symbols.length} instrument{symbols.length === 1 ? "" : "s"}</Badge>
      </header>

      <Section
        title="CSV folder"
        subtitle={folder ? `${folder} · symbols are detected from filenames like AUDJPY-M1-No Session.csv` : "Scanning the raw data folder…"}
        right={
          <div className="section-actions">
            {newCount > 0 && (
              <button className="btn primary tiny" onClick={importNew} disabled={busy || scanning || !!importing}>
                {importing ? `Importing ${importing}…` : `Import ${newCount} new`}
              </button>
            )}
            <button className="btn tiny" onClick={loadFiles} disabled={scanning}>
              {scanning ? "Scanning…" : "Refresh"}
            </button>
          </div>
        }
      >
        {files.length === 0 ? (
          <div className="empty">
            {scanning ? "Scanning…" : "No CSV files found. Drop broker exports into the folder shown above, then press Refresh."}
          </div>
        ) : (
          <div className="csv-list">
            {files.map((file) => (
              <div className="csv-row" key={file.name}>
                <div className="csv-main">
                  <div className="csv-name">{file.name}</div>
                  <div className="csv-meta">
                    {fmtBytes(file.size_bytes)} · modified {file.modified.replace("T", " ")}
                    {file.imported && file.imported_rows != null && (
                      <> · {file.imported_rows.toLocaleString()} bars imported</>
                    )}
                  </div>
                </div>
                <div className="csv-symbol">
                  {file.symbol
                    ? <Badge tone="accent">{file.symbol}</Badge>
                    : <Badge tone="bad">no symbol</Badge>}
                </div>
                <div className="csv-status">
                  {file.error
                    ? <span className="muted">{file.error}</span>
                    : file.imported
                      ? <Badge tone="good">imported</Badge>
                      : <Badge>new</Badge>}
                </div>
                <div className="csv-action">
                  <button className="btn tiny" onClick={() => importFile(file)}
                    disabled={busy || scanning || !!importing || !file.symbol}>
                    {importing === file.name ? "Importing…" : file.imported ? "Re-import" : "Import"}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
        <ErrorBox error={error} />
        {message && <div className="ok-box">{message}</div>}
      </Section>

      {!filesLoaded ? (
        <Loading what="Reading CSV folder" />
      ) : visibleSymbols.length === 0 ? (
        <div className="empty">No imported symbols match the CSV files recognized above. Import a recognized CSV to see symbol details.</div>
      ) : (
        <>
          <div className="checklist">
            <div className={`check ${files.length && files.every((f) => f.imported || !f.symbol) ? "done" : ""}`}>
              <span className="check-mark">{files.length && files.every((f) => f.imported || !f.symbol) ? "✓" : "1"}</span>
              <div><strong>Import your CSV files</strong><span className="muted">Bring broker exports into SQX.</span></div>
            </div>
            <div className={`check ${symbols.some((s) => (s.bar_caches || []).length > 0) ? "done" : ""}`}>
              <span className="check-mark">{symbols.some((s) => (s.bar_caches || []).length > 0) ? "✓" : "2"}</span>
              <div><strong>Build at least one timeframe</strong><span className="muted">Signals need H4/H1/etc. bars.</span></div>
            </div>
            <div className={`check ${symbols.length > 0 ? "done" : ""}`}>
              <span className="check-mark">{symbols.length > 0 ? "✓" : "3"}</span>
              <div><strong>Ready to generate</strong><span className="muted">Go to Generator and start a search.</span></div>
            </div>
          </div>
          <div className="chips">
            {visibleSymbols.map((s) => (
              <button key={s.symbol} className={`chip ${info?.symbol === s.symbol ? "active" : ""}`}
                onClick={() => setSelected(s.symbol)}>{s.symbol}</button>
            ))}
          </div>

          {info && (
            <>
              <SymbolStatCards info={info} />

              <Section title="Timeframes" subtitle="Signals use the chosen timeframe; fills always use the M1 series.">
                <SymbolTimeframeCards info={info} onBuild={doResample} buildingTf={busy} />
              </Section>

              {instrument && (
                <div className="section-actions" style={{ marginBottom: 8 }}>
                  <label className="btn tiny" style={{ cursor: "pointer" }}>
                    {savingInstrument ? "Importing..." : "Import MT5 spec (JSON)"}
                    <input type="file" accept=".json,application/json" style={{ display: "none" }}
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) importMt5Spec(f);
                        e.target.value = "";
                      }}
                      disabled={savingInstrument || !info} />
                  </label>
                </div>
              )}
              {instrument && (
                <Section title="Instrument economics"
                  subtitle="Contract size, pip size and quote conversion drive the engine's money maths and exported EAs; cost fields are broker defaults for reference."
                  right={<Badge tone={instrument.source === "manual" ? "good" : "accent"}>{instrument.source}</Badge>}>
                  <div className="form-grid">
                    <Field label="Contract size" hint="Units of quote currency per 1.0 price move, per lot">
                      <Num value={instrument.contract_size} step={1} min={0}
                        onChange={(v) => setInstrument({ ...instrument, contract_size: v })} />
                    </Field>
                    <Field label="Pip size" hint="FX: 0.0001 (0.01 for JPY); gold: 0.01">
                      <Num value={instrument.pip_size} step={0.0001} min={0}
                        onChange={(v) => setInstrument({ ...instrument, pip_size: v })} />
                    </Field>
                    <Field label="Tick size">
                      <Num value={instrument.tick_size} step={0.0001} min={0}
                        onChange={(v) => setInstrument({ ...instrument, tick_size: v })} />
                    </Field>
                    <Field label="Digits">
                      <Num value={instrument.digits} step={1} min={0}
                        onChange={(v) => setInstrument({ ...instrument, digits: v })} />
                    </Field>
                    <Field label="Quote currency">
                      <input value={instrument.quote_currency}
                        onChange={(e) => setInstrument({ ...instrument, quote_currency: e.target.value.toUpperCase() })} />
                    </Field>
                    <Field label="Account currency">
                      <input value={instrument.account_currency}
                        onChange={(e) => setInstrument({ ...instrument, account_currency: e.target.value.toUpperCase() })} />
                    </Field>
                    <Field label="Quote → account conversion"
                      hint="quote: same currency; inverse_price: divide by price (JPY quote); static: fixed rate">
                      <select value={instrument.conversion}
                        onChange={(e) => setInstrument({ ...instrument, conversion: e.target.value as InstrumentInfo["conversion"] })}>
                        <option value="quote">quote</option>
                        <option value="inverse_price">inverse_price</option>
                        <option value="static">static</option>
                      </select>
                    </Field>
                    <Field label="Conversion rate" hint="Only used by static conversion">
                      <Num value={instrument.conversion_rate} step={0.0001} min={0}
                        onChange={(v) => setInstrument({ ...instrument, conversion_rate: v })} />
                    </Field>
                    <Field label="Commission / lot" hint="Per side, account currency">
                      <Num value={instrument.commission_per_lot} step={0.5} min={0}
                        onChange={(v) => setInstrument({ ...instrument, commission_per_lot: v })} />
                    </Field>
                    <Field label="Default spread (pips)">
                      <Num value={instrument.spread_pips} step={0.1} min={0}
                        onChange={(v) => setInstrument({ ...instrument, spread_pips: v })} />
                    </Field>
                    <Field label="Swap long / lot / night" hint="Account currency per night; negative means a cost">
                      <Num value={instrument.swap_long_per_lot ?? 0} step={0.1}
                        onChange={(v) => setInstrument({ ...instrument, swap_long_per_lot: v })} />
                    </Field>
                    <Field label="Swap short / lot / night" hint="Account currency per night; positive means a credit">
                      <Num value={instrument.swap_short_per_lot ?? 0} step={0.1}
                        onChange={(v) => setInstrument({ ...instrument, swap_short_per_lot: v })} />
                    </Field>
                    <Field label="Triple swap day" hint="0 = Monday ... 6 = Sunday; charged at the next 00:00">
                      <Num value={instrument.swap_triple_day ?? 2} step={1} min={0}
                        onChange={(v) => setInstrument({ ...instrument, swap_triple_day: Math.round(v) })} />
                    </Field>
                    <Field label="Pip value / lot" hint="Account currency; 0 when it varies with price">
                      <span className="muted">{instrument.tick_value ? fmt(instrument.tick_value, 2) : "varies"}</span>
                    </Field>
                  </div>
                  <div className="section-actions">
                    <button className="btn primary tiny" onClick={saveInstrument} disabled={savingInstrument}>
                      {savingInstrument ? "Saving…" : "Save economics"}
                    </button>
                  </div>
                </Section>
              )}

              <Section title="Market hours"
                subtitle="Broker trading sessions in the data's clock. Entries outside these hours are blocked, as the MT5 tester does. Use HH:MM-HH:MM; separate sessions with a comma; leave a day blank when the market is closed.">
                <div className="form-grid">
                  {DAYS.map(([day, label]) => (
                    <Field key={day} label={label}>
                      <input value={hours[day] ?? ""} placeholder="01:01-23:59"
                        onChange={(e) => setHours({ ...hours, [day]: e.target.value })} />
                    </Field>
                  ))}
                </div>
                <div className="section-actions">
                  <button className="btn primary tiny" onClick={saveInstrument} disabled={savingInstrument || !instrument}>
                    {savingInstrument ? "Saving…" : "Save market hours"}
                  </button>
                </div>
              </Section>

              <Section title="Quality report" subtitle={info.source_file}>
                <div className="quality-grid">
                  <div><span>Source rows</span><b>{info.quality?.rows?.toLocaleString() ?? "—"}</b></div>
                  <div><span>Invalid rows</span><b>{info.quality?.invalid_rows ?? 0}</b></div>
                  <div><span>Duplicate timestamps</span><b>{info.quality?.duplicate_rows ?? 0}</b></div>
                  <div><span>Gaps &gt; 1 min</span><b>{info.quality?.gaps_over_1min?.toLocaleString() ?? "—"}</b></div>
                  <div><span>Gaps &gt; 1 day</span><b>{info.quality?.gaps_over_1day?.toLocaleString() ?? "—"}</b></div>
                  <div><span>Imported</span><b>{String(info.imported_at || "").slice(0, 19)}</b></div>
                </div>
                {info.quality?.years && (
                  <div className="year-bars">
                    {Object.entries(info.quality.years).map(([y, n]) => {
                      const max = Math.max(...Object.values(info.quality.years));
                      return (
                        <div className="year-bar" key={y} title={`${y}: ${n.toLocaleString()} bars`}>
                          <div className="bar" style={{ height: `${Math.max(6, (n / max) * 100)}%` }} />
                          <span>{y.slice(2)}</span>
                        </div>
                      );
                    })}
                  </div>
                )}
              </Section>
            </>
          )}
        </>
      )}
    </div>
  );
}
