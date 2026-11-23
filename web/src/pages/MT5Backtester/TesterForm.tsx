import React from "react";
import { Badge, Field } from "../../components";
import type { BankInfo } from "../../types";
import { LOGIN_KEY, QUALITY, SERVER_KEY } from "./types";

/* Bank, symbol, period and account settings for the strategy tester. */
export function TesterForm({ orderedBanks, bankId, setBankId, symbol, setSymbol,
  symbolChoices, symbolKnown, terminalSymbols, fromDate, setFromDate, toDate,
  setToDate, model, setModel, login, setLogin, server, setServer, password,
  setPassword }: {
  orderedBanks: BankInfo[];
  bankId: string;
  setBankId: (value: string) => void;
  symbol: string;
  setSymbol: (value: string) => void;
  symbolChoices: string[];
  symbolKnown: boolean;
  terminalSymbols: string[];
  fromDate: string;
  setFromDate: (value: string) => void;
  toDate: string;
  setToDate: (value: string) => void;
  model: number;
  setModel: (value: number) => void;
  login: string;
  setLogin: (value: string) => void;
  server: string;
  setServer: (value: string) => void;
  password: string;
  setPassword: (value: string) => void;
}) {
  return (
    <div className="form-grid">
      <Field label="Strategy bank" className="span-2"
        hint="Banks created by the stress pipeline are listed first. Each strategy runs on its own timeframe.">
        <select value={bankId} onChange={(e) => setBankId(e.target.value)}>
          {orderedBanks.length === 0 && <option value="">No banks yet</option>}
          {orderedBanks.map((b) => (
            <option key={b.bank_id} value={b.bank_id}>
              {b.bank_id} · {b.name} · {b.count} · {b.group || "—"}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Symbol for the tester" className="span-2"
        hint={`Detected from the terminal's downloaded history (${terminalSymbols.length} symbols). A typed symbol is always used as-is.`}>
        <input list="mt5-symbol-list" value={symbol}
          placeholder="EURUSD" onChange={(e) => setSymbol(e.target.value)} />
        <datalist id="mt5-symbol-list">
          {symbolChoices.map((s) => <option key={s} value={s} />)}
        </datalist>
        {!symbolKnown && (
          <div className="inline-note">
            <Badge tone="warn">not in terminal history</Badge>
            <span className="muted">
              {symbol.trim()} was not found among the terminal's symbols; the
              tester may need to download its history first.
            </span>
          </div>
        )}
      </Field>
      <Field label="Tester from">
        <input type="date" value={fromDate} onChange={(e) => setFromDate(e.target.value)} />
      </Field>
      <Field label="Tester to">
        <input type="date" value={toDate} onChange={(e) => setToDate(e.target.value)} />
      </Field>
      <Field label="Backtest quality" className="span-2"
        hint="MT5 tick-generation model. Higher quality is slower but tracks the SQX M1 fills more closely; real ticks need broker tick history.">
        <select value={model} onChange={(e) => setModel(Number(e.target.value))}>
          {QUALITY.map((q) => <option key={q.value} value={q.value}>{q.label}</option>)}
        </select>
      </Field>
      <Field label="Account login"
        hint="Optional. Written to the run config so the tester can log in by itself; the tester refuses to start without an account.">
        <input value={login} placeholder="12345678" inputMode="numeric"
          onChange={(e) => {
            setLogin(e.target.value);
            try { localStorage.setItem(LOGIN_KEY, e.target.value); } catch {}
          }} />
      </Field>
      <Field label="Account server"
        hint="Optional. The broker's server name as printed in the terminal's login window.">
        <input value={server} placeholder="FTMO-Server"
          onChange={(e) => {
            setServer(e.target.value);
            try { localStorage.setItem(SERVER_KEY, e.target.value); } catch {}
          }} />
      </Field>
      <Field label="Account password" className="span-2"
        hint="Optional and never stored: it is only written into the generated run config. Leave all three blank if the terminal is already logged in.">
        <input type="password" value={password} placeholder="••••••••"
          autoComplete="off"
          onChange={(e) => setPassword(e.target.value)} />
      </Field>
    </div>
  );
}
