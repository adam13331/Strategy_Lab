import React from "react";
import { Badge, Field, Section } from "../../components";
import type { Check } from "./types";

function CheckRow({ ok, label, value, detail }: {
  ok: boolean; label: string; value?: string | null; detail?: string;
}) {
  return (
    <div>
      <span>
        <Badge tone={ok ? "good" : "bad"}>{ok ? "✓" : "✗"}</Badge>{" "}
        {label}
        {detail && <span className="muted small"> · {detail}</span>}
      </span>
      <b className="mono" style={{ wordBreak: "break-all" }}>{value || "—"}</b>
    </div>
  );
}

/* Terminal folder input and the checklist of everything a compile and tester
   run needs. */
export function TerminalSection({ folder, setFolder, runCheck, checking, check }: {
  folder: string;
  setFolder: (value: string) => void;
  runCheck: (raw: string, remember: boolean) => void;
  checking: boolean;
  check: Check | null;
}) {
  const missingPreview = check?.indicators.missing.slice(0, 10).join(", ") || "";

  return (
    <Section title="MetaTrader 5 terminal"
      subtitle="Point at the folder that holds terminal64.exe (on Linux this is the Wine folder, for example ~/.wine/drive_c/Program Files/MetaTrader 5).">
      <div className="form-grid">
        <Field label="Terminal folder" className="span-2"
          hint="The folder is remembered in this browser.">
          <div className="head-actions" style={{ flexWrap: "nowrap" }}>
            <input style={{ flex: 1, minWidth: 260 }} value={folder}
              placeholder="/home/user/.wine/drive_c/Program Files/MetaTrader 5"
              onChange={(e) => setFolder(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") runCheck(folder, true); }} />
            <button className="btn primary" onClick={() => runCheck(folder, true)}
              disabled={checking || !folder.trim()}>
              {checking ? "Checking…" : "Check terminal"}
            </button>
          </div>
        </Field>
      </div>

      {check && (
        <div className="config-list" style={{ marginTop: 6 }}>
          <CheckRow ok={check.terminal.ok} label="Terminal executable"
            value={check.terminal.path} />
          <CheckRow ok={check.metaeditor.ok} label="MetaEditor (compile)"
            value={check.metaeditor.path}
            detail={check.metaeditor.ok ? undefined : "needed to compile EAs"} />
          <CheckRow ok={check.mql5.ok} label="MQL5 data folder"
            value={check.mql5.path}
            detail={check.mql5.candidates.length > 1
              ? `${check.mql5.candidates.length} candidates` : undefined} />
          <CheckRow ok={check.experts.ok} label="Experts folder"
            value={check.experts.target} />
          <CheckRow ok={check.indicators.found === check.indicators.expected}
            label="SQX indicators pasted"
            value={check.indicators.path}
            detail={`${check.indicators.found}/${check.indicators.expected} found` +
              (check.indicators.folder ? ` in "${check.indicators.folder}"` : "")} />
        </div>
      )}

      {check && !check.indicators.ok && (
        <div className="inline-note" style={{ marginTop: 12 }}>
          <Badge tone="warn">no indicators</Badge>
          <span className="muted">
            Export the indicator pack from the Generation page and paste the
            .mq5 files into {check.indicators.path || "MQL5/Indicators"}.
          </span>
        </div>
      )}
      {check && check.indicators.ok && check.indicators.missing.length > 0 && (
        <p className="muted small" style={{ marginTop: 10 }}>
          Missing indicators: {missingPreview}
          {check.indicators.missing.length > 10
            ? ` … +${check.indicators.missing.length - 10} more` : ""}
        </p>
      )}
      {check?.notes.map((n) => (
        <p key={n} className="muted small" style={{ marginTop: 6 }}>· {n}</p>
      ))}
    </Section>
  );
}
