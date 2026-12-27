import React, { useEffect, useState } from "react";
import { api, fmt } from "../api";
import { ErrorBox, Field, Loading, Num, Section, Toggle } from "../components";
import type { BankInfo } from "../types";

type Perf = "low_memory" | "balanced" | "high_throughput";

type Settings = {
  max_ram_mb: number;
  performance: Perf;
  workers: number;
  clear_cache_after_run: boolean;
  rust_only: boolean;
};

type Payload = {
  settings: Settings;
  system: { cpu_count: number; total_ram_mb: number };
  effective: { workers: number; cache_budget_mb: number; engine_slots?: number };
  engine?: { rust_available: boolean };
  cache: { entries: number; bytes: number; budget: number };
  auth?: { protected: boolean; username: string | null };
};

const PROFILES: { value: Perf; label: string; blurb: string }[] = [
  {
    value: "low_memory",
    label: "Low memory",
    blurb: "Fewer workers, small cache. Use on laptops or alongside other apps.",
  },
  {
    value: "balanced",
    label: "Balanced",
    blurb: "Leaves some headroom for the desktop and stress runs.",
  },
  {
    value: "high_throughput",
    label: "High throughput",
    blurb: "Default. Uses every core and a larger cache. Fastest, but needs plenty of RAM.",
  },
];

const mb = (bytes: number) => fmt(bytes / (1024 * 1024), 1) + " MB";

export function SettingsPage() {
  const [payload, setPayload] = useState<Payload | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [bankCount, setBankCount] = useState<number | null>(null);
  const [clearing, setClearing] = useState(false);
  const [loginUser, setLoginUser] = useState("");
  const [loginPass, setLoginPass] = useState("");
  const [loginConfirm, setLoginConfirm] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [parts, setParts] = useState<string[]>([]);
  const [deleting, setDeleting] = useState(false);

  const DELETE_PARTS: { id: string; label: string; blurb: string }[] = [
    { id: "runs", label: "Generated runs and strategies", blurb: "Every generation run, its accepted strategies, attempts and events." },
    { id: "banks", label: "All databanks", blurb: "Every bank in every group, with its stored strategies." },
    { id: "archives", label: "Permanent archive records", blurb: "Saved archive records and revalidation marks. Hall of Fame banks are removed with databanks." },
    { id: "stress", label: "Stress runs", blurb: "Every validation run and its stored verdicts." },
    { id: "mt5", label: "MT5 parity runs", blurb: "Every MT5 tester run, its results and saved artifacts." },
    { id: "templates", label: "Saved generation templates", blurb: "Generation templates stored on the server." },
    { id: "settings", label: "Runtime settings", blurb: "Memory, workers, performance profile, cache and engine options back to defaults." },
  ];

  function togglePart(id: string) {
    setParts((cur) => cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]);
  }

  async function deleteParts() {
    if (!parts.length) return;
    if (!window.confirm("Delete the selected stored parts? This cannot be undone.")) return;
    setDeleting(true); setError(null); setMessage(null);
    try {
      await api.post("/api/settings/delete", { parts });
      setParts([]);
      await load();
      setMessage("The selected parts were deleted or reset.");
    } catch (e) { setError(String(e)); }
    finally { setDeleting(false); }
  }

  async function load() {
    try {
      const [d, banks] = await Promise.all([
        api.get<Payload>("/api/settings"),
        api.get<BankInfo[]>("/api/banks").catch(() => [] as BankInfo[]),
      ]);
      setPayload(d);
      setSettings(d.settings);
      setBankCount(banks.length);
      if (d.auth?.username) setLoginUser(d.auth.username);
    } catch (e) { setError(String(e)); }
  }

  useEffect(() => { load(); }, []);

  function upd(change: (s: Settings) => void) {
    setSettings((s) => {
      if (!s) return s;
      const next = { ...s };
      change(next);
      return next;
    });
  }

  async function save() {
    if (!settings) return;
    setSaving(true); setError(null); setMessage(null);
    try {
      const d = await api.post<Payload>("/api/settings", settings);
      setPayload(d);
      setSettings(d.settings);
      setMessage("Settings saved. They apply to the next run.");
    } catch (e) { setError(String(e)); }
    finally { setSaving(false); }
  }

  async function clearCache() {
    setError(null); setMessage(null);
    try {
      const d = await api.post<Payload & { freed_bytes: number }>("/api/settings/clear-cache");
      setPayload(d);
      setMessage(`Freed ${mb(d.freed_bytes)} of indicator cache.`);
    } catch (e) { setError(String(e)); }
  }

  async function clearBanks() {
    if (!window.confirm("Delete every databank and all of its strategies? "
      + "This cannot be undone.")) return;
    setClearing(true); setError(null); setMessage(null);
    try {
      const d = await api.post<{ deleted: number; removed_dirs: number }>(
        "/api/settings/clear-banks");
      setBankCount(0);
      setMessage(`Deleted ${d.deleted} databank${d.deleted === 1 ? "" : "s"} `
        + "and all their strategies.");
    } catch (e) { setError(String(e)); }
    finally { setClearing(false); }
  }

  async function saveLogin() {
    setError(null); setMessage(null);
    if (!loginUser.trim()) { setError("Enter a username."); return; }
    if (loginPass.length < 4) { setError("The password must be at least 4 characters."); return; }
    if (loginPass !== loginConfirm) { setError("The two passwords do not match."); return; }
    setAuthBusy(true);
    try {
      await api.post("/api/auth/credentials", { username: loginUser.trim(), password: loginPass });
      setLoginPass(""); setLoginConfirm("");
      await load();
      setMessage("Login saved. Other devices must sign in with this username and password.");
    } catch (e) { setError(String(e)); }
    finally { setAuthBusy(false); }
  }

  async function removeLogin() {
    if (!window.confirm("Turn off the login? Anyone who can reach this server will be able to use it.")) return;
    setAuthBusy(true); setError(null); setMessage(null);
    try {
      await api.del("/api/auth/credentials");
      setLoginUser(""); setLoginPass(""); setLoginConfirm("");
      await load();
      setMessage("Login turned off.");
    } catch (e) { setError(String(e)); }
    finally { setAuthBusy(false); }
  }

  if (!payload || !settings) return <Loading what="Loading settings" />;

  const total = payload.system.total_ram_mb;
  const unlimited = settings.max_ram_mb === 0;

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Settings</h1>
          <p>Control how much memory the engine uses so generation never runs out of RAM.</p>
        </div>
        <div className="head-actions">
          <button className="btn primary" onClick={save} disabled={saving}>
            {saving ? "Saving…" : "Save settings"}
          </button>
        </div>
      </header>

      <ErrorBox error={error} />
      {message && <div className="ok-box">{message}</div>}

      <Section
        title="Memory budget"
        subtitle={`This machine reports ${total ? fmt(total, 0) + " MB" : "unknown"} of RAM and ${payload.system.cpu_count} CPU cores.`}
      >
        <div className="preset-grid" style={{ marginBottom: 14 }}>
          <button
            className={`preset-card ${unlimited ? "active" : ""}`}
            onClick={() => upd((s) => { s.max_ram_mb = 0; })}
          >
            <strong>Automatic</strong>
            <span className="muted">Let SQX choose a safe budget from the performance profile.</span>
          </button>
          {total > 0 && (
            <>
              <button
                className="preset-card"
                onClick={() => upd((s) => { s.max_ram_mb = Math.round(total * 0.5); })}
              >
                <strong>Use half ({fmt(total * 0.5, 0)} MB)</strong>
                <span className="muted">Comfortable default for most desktops.</span>
              </button>
              <button
                className="preset-card"
                onClick={() => upd((s) => { s.max_ram_mb = Math.round(total * 0.75); })}
              >
                <strong>Use 75% ({fmt(total * 0.75, 0)} MB)</strong>
                <span className="muted">More speed, still leaves headroom for other apps.</span>
              </button>
            </>
          )}
        </div>

        <div className="form-grid">
          <Field
            label="Available RAM for SQX"
            hint="0 means automatic. The indicator cache is capped at ~35% of this, the rest is for bars and contexts."
          >
            <Num value={settings.max_ram_mb} min={0} step={512} suffix="MB"
              onChange={(v) => upd((s) => { s.max_ram_mb = Math.max(0, v); })} />
          </Field>
          <Field label="Worker threads" hint="0 uses the performance profile. Lower this if the PC feels sluggish.">
            <Num value={settings.workers} min={0} step={1}
              onChange={(v) => upd((s) => { s.workers = Math.max(0, v); })} />
          </Field>
        </div>
        <p className="hint">
          RAM budget {mb(payload.effective.cache_budget_mb * 1024 * 1024)} for the indicator
          cache · {payload.effective.workers} workers effective.
        </p>
      </Section>

      <Section title="Performance profile" subtitle="Profiles set defaults for workers and cache size.">
        <div className="preset-grid">
          {PROFILES.map((p) => (
            <button
              key={p.value}
              className={`preset-card ${settings.performance === p.value ? "active" : ""}`}
              onClick={() => upd((s) => { s.performance = p.value; })}
            >
              <strong>{p.label}</strong>
              <span className="muted">{p.blurb}</span>
            </button>
          ))}
        </div>
      </Section>

      <Section
        title="Engine"
        subtitle="The Rust engine evaluates a whole attempt per call. The Python engine is only a fallback for indicators the Rust engine cannot compute."
      >
        <div className="inline-note">
          <Toggle
            value={settings.rust_only}
            onChange={(v) => upd((s) => { s.rust_only = v; })}
            label="Rust only — never fall back to Python (default on)"
          />
        </div>
        <p className="hint" style={{ marginTop: 8 }}>
          {payload.engine?.rust_available === false
            ? "The Rust engine binary was not found. Build rust/sqx-gen (cargo build --release) before enabling this."
            : "With this on, a generation refuses to start while an enabled indicator is Python-only, and a failed Rust call is recorded as an error instead of being re-run in Python. One engine process is kept per worker, so lower the worker count if RAM runs short."}
        </p>
        <p className="hint">
          {payload.effective.engine_slots ?? payload.effective.workers} Rust engine
          slot{payload.effective.engine_slots === 1 ? "" : "s"} for
          {" "}{payload.effective.workers} worker{payload.effective.workers === 1 ? "" : "s"}.
        </p>
      </Section>

      <Section
        title="Cache"
        subtitle="The engine caches indicator values to avoid recomputing them. Clearing it releases memory immediately."
        right={<button className="btn" onClick={clearCache}>Clear cache now</button>}
      >
        <div className="stat-grid">
          <div className="stat">
            <span className="stat-label">Cached entries</span>
            <span className="stat-value">{fmt(payload.cache.entries, 0)}</span>
          </div>
          <div className="stat">
            <span className="stat-label">In use</span>
            <span className="stat-value">{mb(payload.cache.bytes)}</span>
          </div>
          <div className="stat">
            <span className="stat-label">Budget</span>
            <span className="stat-value">{mb(payload.cache.budget)}</span>
          </div>
        </div>
        <div className="inline-note" style={{ marginTop: 12 }}>
          <Toggle
            value={settings.clear_cache_after_run}
            onChange={(v) => upd((s) => { s.clear_cache_after_run = v; })}
            label="Clear the cache automatically when a run finishes"
          />
        </div>
      </Section>

      <Section
        title="Access"
        subtitle="Set a username and password to require sign-in. Do this before other devices connect to this server over Tailscale."
        right={payload.auth?.protected ? (
          <button className="btn danger" onClick={removeLogin} disabled={authBusy}>
            Turn off login
          </button>
        ) : undefined}
      >
        <div className="stat-grid" style={{ marginBottom: 14 }}>
          <div className="stat">
            <span className="stat-label">Login</span>
            <span className="stat-value">{payload.auth?.protected ? "On" : "Off"}</span>
          </div>
          <div className="stat">
            <span className="stat-label">Username</span>
            <span className="stat-value">{payload.auth?.username ?? "—"}</span>
          </div>
        </div>
        <div className="form-grid">
          <Field label="Username" hint="Used on the login page.">
            <input value={loginUser} autoComplete="username"
              onChange={(e) => setLoginUser(e.target.value)} />
          </Field>
          <Field label="Password" hint="At least 4 characters. Saving signs out other devices.">
            <input type="password" value={loginPass} autoComplete="new-password"
              onChange={(e) => setLoginPass(e.target.value)} />
          </Field>
          <Field label="Repeat password">
            <input type="password" value={loginConfirm} autoComplete="new-password"
              onChange={(e) => setLoginConfirm(e.target.value)} />
          </Field>
        </div>
        <div style={{ marginTop: 12 }}>
          <button className="btn primary" onClick={saveLogin} disabled={authBusy}>
            {authBusy ? "Saving…" : payload.auth?.protected ? "Change login" : "Save login"}
          </button>
        </div>
      </Section>

      <Section
        title="Delete and reset"
        subtitle="Choose which stored strategies or settings to delete or return to defaults. Select one or more parts."
      >
        <div className="checklist" style={{ gridTemplateColumns: "1fr" }}>
          {DELETE_PARTS.map((p) => (
            <label key={p.id} className="check" style={{ cursor: "pointer" }}>
              <input type="checkbox" checked={parts.includes(p.id)}
                onChange={() => togglePart(p.id)} />
              <div>
                <strong>{p.label}</strong>
                <span className="muted">{p.blurb}</span>
              </div>
            </label>
          ))}
        </div>
        <div style={{ marginTop: 12 }}>
          <button className="btn danger" onClick={deleteParts}
            disabled={!parts.length || deleting}>
            {deleting ? "Working…" : `Delete selected (${parts.length})`}
          </button>
        </div>
      </Section>

      <Section
        title="Databanks"
        subtitle="Every databank written by generation, validation or the stress pipeline, across all groups. Deleting removes the banks with their strategies and stored equity and trades."
        right={
          <button className="btn danger" onClick={clearBanks}
            disabled={clearing || bankCount === 0}>
            {clearing ? "Deleting…" : "Delete all databanks"}
          </button>
        }
      >
        <div className="stat-grid">
          <div className="stat">
            <span className="stat-label">Databanks</span>
            <span className="stat-value">{bankCount === null ? "—" : bankCount}</span>
          </div>
        </div>
      </Section>
    </div>
  );
}
