import React, { useEffect, useMemo, useState } from "react";
import { api, fmt } from "../../api";
import { Badge, ErrorBox } from "../../components";
import { Constraints } from "./Constraints";
import { Mt5Strategies, type Mt5Strategy, type UploadError } from "./Mt5Strategies";
import { ProfileSection } from "./ProfileSection";
import { PortfolioResults } from "./Results";
import type { Composed, ProfileDef, StageMap } from "./types";

type ComposeBody = {
  strategy_ids: string[];
  max_corr: number;
  vol_target: number;
  min_strategies: number;
  max_strategies: number;
  profile: string;
  profile_overrides: Record<string, number>;
  stages: StageMap;
};

/* The portfolio page container: uploaded MT5 strategies, the profile and
   constraint panels, the compose request and the results. */
export function PortfolioPage() {
  const [rows, setRows] = useState<Mt5Strategy[]>([]);
  const [rowsLoading, setRowsLoading] = useState(true);
  const [selected, setSelected] = useState<string[]>([]);
  const [uploading, setUploading] = useState(false);
  const [uploadErrors, setUploadErrors] = useState<UploadError[]>([]);

  const [profiles, setProfiles] = useState<ProfileDef[]>([]);
  const [profileId, setProfileId] = useState("personal");
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [stages, setStages] = useState<StageMap>({});
  const [maxCorr, setMaxCorr] = useState(0.5);
  const [minStrategies, setMinStrategies] = useState(1);
  const [maxStrategies, setMaxStrategies] = useState(12);
  const [composing, setComposing] = useState(false);
  const [result, setResult] = useState<Composed | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function loadStrategies(selectNew: string[] = []) {
    setRowsLoading(true);
    try {
      const list = await api.get<Mt5Strategy[]>("/api/portfolio/mt5/strategies");
      setRows(list);
      setSelected((cur) => {
        const ids = new Set(list.map((r) => r.strategy_id));
        const keep = cur.filter((id) => ids.has(id));
        for (const id of selectNew) if (ids.has(id) && !keep.includes(id)) keep.push(id);
        return keep;
      });
    } catch (e) { setError(String(e)); }
    setRowsLoading(false);
  }

  useEffect(() => {
    loadStrategies();
    api.get<ProfileDef[]>("/api/portfolio/profiles")
      .then(setProfiles)
      .catch((e) => setError(String(e)));
  }, []);

  function toggle(id: string) {
    setSelected((cur) => cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id]);
  }

  async function upload(files: File[]) {
    setUploading(true); setError(null); setUploadErrors([]);
    try {
      const form = new FormData();
      for (const file of files) form.append("files", file);
      const r = await fetch("/api/portfolio/mt5/upload", { method: "POST", body: form });
      if (!r.ok) throw new Error(await r.text());
      const data = await r.json();
      setUploadErrors(data.errors || []);
      const added = (data.uploaded || []).map((u: { strategy_id: string }) => u.strategy_id);
      setResult(null);
      await loadStrategies(added);
    } catch (e) { setError(String(e)); }
    setUploading(false);
  }

  async function remove(row: Mt5Strategy) {
    if (!window.confirm(`Delete ${row.name}?`)) return;
    setError(null);
    try {
      const r = await fetch(
        `/api/portfolio/mt5/strategies/${encodeURIComponent(row.strategy_id)}`,
        { method: "DELETE" });
      if (!r.ok) throw new Error(await r.text());
      setSelected((cur) => cur.filter((id) => id !== row.strategy_id));
      setResult(null);
      await loadStrategies();
    } catch (e) { setError(String(e)); }
  }

  const numericOverrides = useMemo(() => {
    const out: Record<string, number> = {};
    for (const [key, raw] of Object.entries(overrides)) {
      const n = Number(raw);
      if (raw.trim() !== "" && Number.isFinite(n)) out[key] = n;
    }
    return out;
  }, [overrides]);

  async function compose(profile = profileId,
                        ov: Record<string, number> = numericOverrides,
                        st: StageMap = stages) {
    if (!selected.length) { setError("Select at least one strategy"); return; }
    setComposing(true); setError(null); setResult(null);
    try {
      const body: ComposeBody = {
        strategy_ids: selected,
        max_corr: maxCorr,
        vol_target: 0.12,
        min_strategies: minStrategies,
        max_strategies: maxStrategies,
        profile,
        profile_overrides: ov,
        stages: profile === "propfirm" ? st : {},
      };
      const r = await api.post<Composed, ComposeBody>(
        "/api/portfolio/compose-mt5", body);
      setResult(r);
    } catch (e) { setError(String(e)); }
    setComposing(false);
  }

  function defaultsFor(id: string): StageMap {
    const p = profiles.find((x) => x.id === id);
    return p?.stage_defaults ? JSON.parse(JSON.stringify(p.stage_defaults)) : {};
  }

  function chooseProfile(id: string) {
    const st = defaultsFor(id);
    setProfileId(id);
    setOverrides({});
    setStages(st);
    if (result) compose(id, {}, st);
  }

  function updateStage(sid: string, key: string, value: string) {
    setStages((prev) => {
      const next: StageMap = { ...prev };
      next[sid] = { ...(prev[sid] || {}) };
      next[sid][key] = value === "" ? null : value;
      return next;
    });
  }

  const activeProfile = profiles.find((p) => p.id === profileId);

  return (
    <div className="page">
      <header className="page-head">
        <div>
          <h1>Portfolio Composer</h1>
          <p>
            Build low-correlation test portfolios from MT5 backtest reports. Each
            uploaded report is a strategy; percent-based sizing combines them
            instead of the fixed lot used during the search.
          </p>
        </div>
        <div className="head-actions">
          {result && (
            <Badge tone="accent">
              {result.selected.length} strategies · avg corr {fmt(result.avg_corr, 2)}
            </Badge>
          )}
        </div>
      </header>

      <ErrorBox error={error} />

      <ProfileSection profiles={profiles} profileId={profileId}
        chooseProfile={chooseProfile} overrides={overrides}
        setOverrides={setOverrides} activeProfile={activeProfile}
        stages={stages} setStages={setStages} defaultsFor={defaultsFor}
        updateStage={updateStage} />

      <Mt5Strategies rows={rows} loading={rowsLoading} selected={selected}
        onToggle={toggle}
        onSelectAll={() => setSelected(rows.map((r) => r.strategy_id))}
        onClear={() => setSelected([])}
        onUpload={upload}
        onDelete={remove}
        uploading={uploading}
        uploadErrors={uploadErrors} />

      <Constraints maxCorr={maxCorr} setMaxCorr={setMaxCorr}
        minStrategies={minStrategies} setMinStrategies={setMinStrategies}
        maxStrategies={maxStrategies} setMaxStrategies={setMaxStrategies}
        composing={composing} canCompose={selected.length > 0}
        onCompose={() => { compose(); }} />

      {result && <PortfolioResults result={result} />}
    </div>
  );
}
