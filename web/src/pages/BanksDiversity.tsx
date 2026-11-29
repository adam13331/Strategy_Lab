import React from "react";
import { api, fmt, pct } from "../api";
import { Badge, ErrorBox, Loading, Section } from "../components";

/* Bank diversity: how many independent ideas a bank actually holds.
   Pairwise correlation of in-sample daily returns, the clusters it forms at a
   threshold, and the coarse families the strategies belong to. */

type Report = {
  bank_id: string; strategies: number; with_equity: number; threshold: number;
  pairs: { count: number; mean: number | null; median: number | null;
           p90: number | null; max: number | null; above_threshold: number };
  clusters: { size: number; members: string[]; representative: string }[];
  families: Record<string, number>;
  top_pairs: { a: string; b: string; corr: number }[];
  median_max_corr: number | null;
  message: string | null;
};

export function BankDiversityPanel({ bankId }: { bankId: string }) {
  const [report, setReport] = React.useState<Report | null>(null);
  const [threshold, setThreshold] = React.useState(0.8);
  const [loading, setLoading] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (!bankId) { setReport(null); return; }
    let alive = true;
    setLoading(true);
    api.get<Report>(`/api/banks/${bankId}/diversity?threshold=${threshold}`)
      .then((r) => { if (alive) setReport(r); })
      .catch((e) => { if (alive) setError(String(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [bankId, threshold]);

  if (error) return <ErrorBox error={error} />;
  if (loading && !report) return <Loading what="Measuring bank diversity" />;
  if (!report) return null;

  const families = Object.entries(report.families || {})
    .sort((a, b) => b[1] - a[1]);
  const largest = families[0]?.[1] ?? 0;
  const independent = report.clusters.filter((c) => c.size > 0).length;

  return (
    <Section title="Diversity"
      subtitle="Pairwise correlation of in-sample daily returns. Clusters at the threshold are strategies that trade the same way; one representative per cluster is what a portfolio can actually use."
      right={
        <div className="toolbar-right">
          <span className="muted small">cluster at</span>
          <input className="search" style={{ maxWidth: 90 }} type="number"
            min={0} max={1} step={0.05} value={threshold}
            onChange={(e) => setThreshold(Number(e.target.value))} />
        </div>
      }>
      {report.message && <div className="callout">{report.message}</div>}

      <div className="stats4">
        <div className="stat">
          <span className="stat-label">Clusters</span>
          <span className="stat-value">{independent}</span>
          <span className="stat-sub">of {report.with_equity} with equity</span>
        </div>
        <div className="stat">
          <span className="stat-label">Median pair corr</span>
          <span className="stat-value">{fmt(report.pairs.median ?? 0, 3)}</span>
          <span className="stat-sub">p90 {fmt(report.pairs.p90 ?? 0, 3)}</span>
        </div>
        <div className="stat">
          <span className="stat-label">Pairs over threshold</span>
          <span className="stat-value">{report.pairs.above_threshold}</span>
          <span className="stat-sub">of {report.pairs.count}</span>
        </div>
        <div className="stat">
          <span className="stat-label">Largest family</span>
          <span className="stat-value">{largest}</span>
          <span className="stat-sub">{families.length} families</span>
        </div>
      </div>

      <div className="two-col" style={{ marginTop: 18 }}>
        <div>
          <h3 className="subhead">Clusters</h3>
          <table className="table">
            <thead><tr><th className="num">Size</th><th>Representative</th>
              <th>Also in it</th></tr></thead>
            <tbody>
              {report.clusters.slice(0, 12).map((c) => (
                <tr key={c.representative}>
                  <td className="num">{c.size}</td>
                  <td className="mono">{c.representative}</td>
                  <td className="small muted">
                    {c.members.filter((m) => m !== c.representative).join(", ")
                      || "—"}
                  </td>
                </tr>
              ))}
              {!report.clusters.length && (
                <tr><td colSpan={3} className="muted">No clusters.</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <div>
          <h3 className="subhead">Most similar pairs</h3>
          <table className="table">
            <thead><tr><th>Strategy A</th><th>Strategy B</th><th className="num">corr</th></tr></thead>
            <tbody>
              {report.top_pairs.map((p) => (
                <tr key={`${p.a}-${p.b}`}>
                  <td className="mono">{p.a}</td>
                  <td className="mono">{p.b}</td>
                  <td className="num">
                    <Badge tone={Math.abs(p.corr) >= report.threshold ? "bad" : "neutral"}>
                      {fmt(p.corr, 3)}
                    </Badge>
                  </td>
                </tr>
              ))}
              {!report.top_pairs.length && (
                <tr><td colSpan={3} className="muted">Too few common days.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      <h3 className="subhead" style={{ marginTop: 18 }}>Families</h3>
      <table className="table">
        <thead><tr><th>Family</th><th className="num">Strategies</th></tr></thead>
        <tbody>
          {families.slice(0, 12).map(([key, count]) => (
            <tr key={key}>
              <td className="mono small">{key}</td>
              <td className="num">{count}</td>
            </tr>
          ))}
          {!families.length && (
            <tr><td colSpan={2} className="muted">No specs stored.</td></tr>
          )}
        </tbody>
      </table>
    </Section>
  );
}
