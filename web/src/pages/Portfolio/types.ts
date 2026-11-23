import { fmt } from "../../api";

export type StrategyItem = {
  strategy_id: string;
  name?: string | null;
  symbol: string;
  timeframe: string;
  trades: number | null;
  sharpe: number | null;
  return_dd: number | null;
  has_data: boolean;
  months: number;
  monthly_vol: number;
  monthly_win_rate: number;
  included: boolean;
  reason: string;
};

export type ProfileRule = {
  key: string; label: string; op: string; threshold: number;
  unit: string; weight: number; rule: string;
};
export type StageCfg = Record<string, number | string | null>;
export type StageMap = Record<string, StageCfg>;
export type ProfileDef = {
  id: string; label: string; subtitle: string;
  rules: ProfileRule[]; notes: string[]; sources: string[];
  stage_defaults?: StageMap;
};
export type ProfileCheck = {
  key: string; label: string; value: number | null; op: string;
  threshold: number; default_threshold: number; custom: boolean;
  unit: string; weight: number; rule: string;
  ok: boolean; points: number;
};
export type ChallengeStage = {
  id: string; label: string; pass_rate: number; attempts: number;
  avg_days: number; breaches: Record<string, number>;
};
export type Challenge = {
  attempts: number; overall_pass_rate: number; stages: ChallengeStage[];
  monthly: {
    mean: number; median: number; positive_pct: number; best: number;
    worst: number; payout: number; profit_split_pct: number; months: number;
  };
  heatmap: { years: number[]; values: (number | null)[][] };
};
export type ProfileEval = {
  id: string; label: string; score: number;
  rules_passed: number; rules_total: number; all_passed: boolean;
  checks: ProfileCheck[];
};

export type Portfolio = {
  id: string;
  label: string;
  weights: Record<string, number>;
  metrics: Record<string, number>;
  score: number;
  profile: ProfileEval;
  challenge?: Challenge;
  equity: { ts: string; equity: number }[];
};

export type Composed = {
  bank_id: string;
  bank_name: string;
  source?: "bank" | "mt5";
  base_balance: number;
  window: { start: string; end: string; months: number };
  max_corr: number;
  vol_target: number;
  strategies: StrategyItem[];
  selected: string[];
  avg_corr: number;
  correlation: { ids: string[]; matrix: (number | null)[][] };
  portfolios: Portfolio[];
  best: string;
  profile: ProfileDef;
  stages: StageMap | null;
};

export function breachSummary(breaches: Record<string, number>): string {
  const names: Record<string, string> = {
    daily_loss: "daily loss", max_loss: "max loss", timeout: "timeout",
    consistency: "consistency", end_of_data: "ran out of data",
  };
  const entries = Object.entries(breaches).filter(([, v]) => v > 0)
    .sort((a, b) => b[1] - a[1]);
  if (!entries.length) return "no breaches";
  return "failed: " + entries.slice(0, 2)
    .map(([k, v]) => `${names[k] || k} ${v}`).join(" · ");
}

export function checkValue(c: ProfileCheck): string {
  if (c.value === null || c.value === undefined) return "—";
  const digits = ["active_days", "months"].includes(c.key) ? 0
    : c.key.endsWith("_pass_rate") ? 1 : 2;
  const text = fmt(c.value, digits);
  if (c.unit === "%") return `${text}%`;
  if (c.unit) return `${text} ${c.unit}`;
  return text;
}

export const METRICS: { key: string; label: string; pct?: boolean; digits?: number }[] = [
  { key: "net_return", label: "Net return", pct: true },
  { key: "ann_return", label: "Annualised return", pct: true },
  { key: "ann_vol", label: "Annualised volatility", pct: true },
  { key: "sharpe", label: "Sharpe ratio" },
  { key: "sortino", label: "Sortino ratio" },
  { key: "max_dd", label: "Max drawdown", pct: true },
  { key: "return_dd", label: "Return / drawdown" },
  { key: "calmar", label: "Calmar ratio" },
  { key: "monthly_win_rate", label: "Monthly win rate", pct: true, digits: 1 },
  { key: "best_month", label: "Best month", pct: true },
  { key: "worst_month", label: "Worst month", pct: true },
];

export function scoreTone(score: number): "good" | "warn" | "bad" {
  return score >= 70 ? "good" : score >= 50 ? "warn" : "bad";
}
