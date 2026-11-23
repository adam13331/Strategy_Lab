import React from "react";
import { fmt } from "../../api";
import { Section } from "../../components";
import type { ProfileDef, StageMap } from "./types";

/* Profile choice, editable thresholds and the prop-firm stage table. */
export function ProfileSection({ profiles, profileId, chooseProfile, overrides,
  setOverrides, activeProfile, stages, setStages, defaultsFor, updateStage }: {
  profiles: ProfileDef[];
  profileId: string;
  chooseProfile: (id: string) => void;
  overrides: Record<string, string>;
  setOverrides: React.Dispatch<React.SetStateAction<Record<string, string>>>;
  activeProfile?: ProfileDef;
  stages: StageMap;
  setStages: React.Dispatch<React.SetStateAction<StageMap>>;
  defaultsFor: (id: string) => StageMap;
  updateStage: (sid: string, key: string, value: string) => void;
}) {
  return (
    <Section title="Profile"
      subtitle="Each profile weights the metrics that decide success for that capital source.">
      <div className="head-actions">
        {profiles.map((p) => (
          <button key={p.id} className={`btn ${profileId === p.id ? "primary" : ""}`}
            onClick={() => chooseProfile(p.id)}>{p.label}</button>
        ))}
        {Object.keys(overrides).length > 0 && (
          <button className="btn tiny" style={{ marginLeft: "auto" }}
            onClick={() => setOverrides({})}>Reset thresholds</button>
        )}
      </div>
      {activeProfile && (
        <>
          <p className="muted small" style={{ marginTop: 10 }}>{activeProfile.subtitle}</p>
          <table className="table" style={{ marginTop: 10 }}>
            <thead>
              <tr><th>Metric</th><th>Threshold</th><th>Weight</th><th>Why</th></tr>
            </thead>
            <tbody>
              {activeProfile.rules.map((r) => (
                <tr key={r.key}>
                  <td>{r.label}</td>
                  <td className="mono">
                    {r.op}{" "}
                    <input type="number" step={0.5} className="mono"
                      style={{ width: 84 }}
                      value={overrides[r.key] ?? String(r.threshold)}
                      onChange={(e) => setOverrides((prev) => ({
                        ...prev, [r.key]: e.target.value,
                      }))} />
                    <span className="muted"> {r.unit}</span>
                    {overrides[r.key] !== undefined && (
                      <span className="muted small"> (default {fmt(r.threshold, 2)})</span>
                    )}
                  </td>
                  <td className="mono">{r.weight}</td>
                  <td className="muted small">{r.rule}</td>
                </tr>
              ))}
            </tbody>
          </table>

          {profileId === "propfirm" && Object.keys(stages).length > 0 && (
            <>
              <div className="head-actions" style={{ marginTop: 16 }}>
                <h3 className="eyebrow" style={{ margin: 0 }}>Prop firm stages</h3>
                <button className="btn tiny"
                  onClick={() => setStages(defaultsFor("propfirm"))}>Reset stages</button>
              </div>
              <p className="muted small">
                Daily basis: fixed = % of the stage's starting balance, trailing = %
                of that day's opening equity. Overall basis: fixed = % of the
                starting balance, trailing = % of the running peak. Leave max days
                or consistency empty to disable that rule.
              </p>
              <div style={{ overflowX: "auto" }}>
                <table className="table">
                  <thead>
                    <tr><th>Stage</th><th>Target %</th><th>Daily loss %</th>
                      <th>Daily basis</th><th>Overall loss %</th><th>Overall basis</th>
                      <th>Min days</th><th>Max days</th><th>Consistency %</th>
                      <th>Payout split %</th></tr>
                  </thead>
                  <tbody>
                    {["stage1", "stage2", "funded"].map((sid) => {
                      const c = stages[sid] || {};
                      const num = (key: string) => (
                        <input type="number" className="mono"
                          step={key === "consistency_pct" ? 1 : 0.5}
                          style={{ width: 68 }}
                          value={String(c[key] ?? "")}
                          onChange={(e) => updateStage(sid, key, e.target.value)} />
                      );
                      return (
                        <tr key={sid}>
                          <td>{String(c.label ?? sid)}</td>
                          <td>{sid === "funded"
                            ? <span className="muted">—</span>
                            : num("profit_target_pct")}</td>
                          <td>{num("daily_loss_pct")}</td>
                          <td>
                            <select value={String(c.daily_mode ?? "fixed")}
                              onChange={(e) => updateStage(sid, "daily_mode", e.target.value)}>
                              <option value="fixed">fixed</option>
                              <option value="trailing">trailing</option>
                            </select>
                          </td>
                          <td>{num("max_loss_pct")}</td>
                          <td>
                            <select value={String(c.max_mode ?? "fixed")}
                              onChange={(e) => updateStage(sid, "max_mode", e.target.value)}>
                              <option value="fixed">fixed</option>
                              <option value="trailing">trailing</option>
                            </select>
                          </td>
                          <td>{num("min_days")}</td>
                          <td>{num("max_days")}</td>
                          <td>{num("consistency_pct")}</td>
                          <td>{sid === "funded"
                            ? num("profit_split_pct")
                            : <span className="muted">—</span>}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="muted small">
                Stage and threshold edits apply to the next composition.
              </p>
            </>
          )}
          {activeProfile.notes.length > 0 && (
            <p className="muted small" style={{ marginTop: 8 }}>
              {activeProfile.notes.join(" ")}
            </p>
          )}
        </>
      )}
    </Section>
  );
}
