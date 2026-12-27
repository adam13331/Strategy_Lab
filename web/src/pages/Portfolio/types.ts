import { fmt } from "../../api";

export type StrategyItem = {
  strategy_id: string;
  archive_id?: string;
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
export type ProfileDef = {
  id: string; label: string; subtitle: string;
  rules: ProfileRule[]; notes: string[]; sources: string[];
};
export type ProfileCheck = {
  key: string; label: string; value: number | null; op: string;
  threshold: number; default_threshold: number; custom: boolean;
  unit: string; weight: number; rule: string; enabled?: boolean;
  ok: boolean; points: number;
};
export type ProfileEval = {
  id: string; label: string; score: number;
  rules_passed: number; rules_total: number; all_passed: boolean;
  weight_total?: number;
  checks: ProfileCheck[];
};

export type TradeShuffle = {
  valid: boolean; rounds: number; trades: number;
  mean: number; median: number; p05: number; p95: number; p99: number; max: number;
};

export type PropResult = {
  valid: boolean; rounds: number; pass_rate: number; passed: number;
  failed_daily_loss: number; failed_total_loss: number; timeout: number;
  median_days_to_pass: number | null;
  profit_target_pct: number; max_daily_loss_pct: number;
  max_total_loss_pct: number; min_trading_days: number; max_days: number;
};

export type Portfolio = {
  id: string;
  label: string;
  weights: Record<string, number>;
  metrics: Record<string, number>;
  score: number;
  profile: ProfileEval;
  equity: { ts: string; equity: number }[];
  trade_shuffle?: TradeShuffle;
  prop?: PropResult;
};

export type PropRules = {
  profit_target_pct: number;
  max_daily_loss_pct: number;
  max_total_loss_pct: number;
  min_trading_days: number;
  max_days: number;
  rounds: number;
};

export type Composed = {
  bank_id: string;
  bank_name: string;
  source?: "bank" | "mt5" | "archive";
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
};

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
