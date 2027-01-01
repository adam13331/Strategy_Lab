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
  method?: string;
  weights: Record<string, number>;
  risk_contribution?: Record<string, number>;
  metrics: Record<string, number>;
  oos_metrics?: Record<string, number>;
  equity: { ts: string; equity: number }[];
  trade_shuffle?: TradeShuffle;
  prop?: PropResult;
  capacity?: Capacity;
};

export type Capacity = {
  valid: boolean;
  participation_rate?: number;
  limited_by?: string | null;
  capacity_volume?: number;
  capacity_notional?: number;
  reason?: string | null;
};

export type PropRules = {
  profit_target_pct: number;
  max_daily_loss_pct: number;
  max_total_loss_pct: number;
  min_trading_days: number;
  max_days: number;
  rounds: number;
};

export type WeightBound = { min: number; max: number };

export type PortfolioRunPayload = {
  strategy_ids: string[];
  weights: Record<string, number>;
  exposure: number;
  label: string;
  symbol?: string;
  symbols?: string[];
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
  weight_bounds?: Record<string, WeightBound>;
  weight_shuffles?: number;
  use_vol_target?: boolean;
  covariance_shrinkage?: number;
  oos_start?: string | null;
  max_p95_dd?: number;
  max_symbol_weight?: number;
  cost_bps?: number;
  correlation_basis?: string;
  benchmark?: {
    symbol: string;
    valid: boolean;
    reason?: string | null;
    portfolio_id?: string;
    metrics?: Record<string, number | null>;
  };
  capacity?: Capacity;
};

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
