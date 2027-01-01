export type ParamRange = {
  min: number; max: number; step: number;
  mode?: "random" | "fixed"; value?: number | null;
};
export type IndicatorSetting = {
  enabled: boolean; weight?: number; params: Record<string, ParamRange>;
};
export type Policy = {
  mode: "always" | "never" | "may";
  type: "fixed" | "atr";
  pips_min: number; pips_max: number; pips_step: number;
  atr_period_min: number; atr_period_max: number; atr_period_step: number;
  atr_mult_min: number; atr_mult_max: number; atr_mult_step: number;
};
export type Trailing = {
  mode: "none" | "use";
  atr_period_min: number; atr_period_max: number; atr_period_step: number;
  atr_mult_min: number; atr_mult_max: number; atr_mult_step: number;
};
import type { RobustnessGate } from "./api-types";
export type EntryOrders = {
  types: ("market" | "limit" | "stop")[];
  max_orders: number;
  distance_type: "fixed" | "atr";
  pips_min: number; pips_max: number; pips_step: number;
  atr_period_min: number; atr_period_max: number; atr_period_step: number;
  atr_mult_min: number; atr_mult_max: number; atr_mult_step: number;
  expiry_bars_min: number; expiry_bars_max: number; expiry_bars_step: number;
};
export type Gates = {
  min_trades: number; min_sharpe: number; max_stagnation_days: number;
  min_return_dd: number; max_drawdown_pct: number; min_profit_factor: number;
  min_win_rate: number;
};
export type QuickChecks = {
  enabled: boolean; start_bar: boolean; start_bar_offsets: number;
  start_bar_min_shift_pct: number; max_sharpe_drop_pct: number;
  cost_multiplier: number; cost_max_sharpe_drop_pct: number;
  skip_trade_pct: number; skip_max_net_drop_pct: number;
};
export type Diversification = {
  enabled: boolean; max_correlation: number; min_trades: number;
  near_duplicate: boolean; family_cap: number; family_cap_pct: number;
};
export type SplitPlan = {
  purge_days: number; quick_checks: QuickChecks;
};
export type RuleComplexity = { min: number; max: number };
export type Rules = {
  entry: RuleComplexity; exit: RuleComplexity;
  entry_long?: RuleComplexity | null; entry_short?: RuleComplexity | null;
  exit_long?: RuleComplexity | null; exit_short?: RuleComplexity | null;
  max_shift: number;
};
export type Config = {
  symbols: string[];
  timeframe: string;
  direction: "long" | "short" | "both";
  opposite_signal: "ignore" | "reverse" | "ignore_or_reverse";
  stop_loss: Policy;
  take_profit: Policy;
  orders: EntryOrders;
  trailing: Trailing;
  rules: Rules;
  indicators: Record<string, IndicatorSetting>;
  session: { start_hour: number; end_hour: number; close_at_end: boolean; days: number[] };
  risk: {
    sizing: "fixed_lot" | "risk_percent"; fixed_lot: number; risk_percent: number;
    leverage: number; balance: number; spread_pips: number;
    commission_per_lot: number; slippage_pips: number;
  };
  acceptance: {
    is_gates: Gates; oos_gates: Gates;
    min_oos_is_net_return: number; min_oos_is_sharpe: number;
    min_oos_is_return_dd: number; min_oos_is_profit_factor: number;
    two_oos_windows?: boolean; min_oos_half_return?: number;
    complexity_penalty?: number;
    diversification?: Diversification;
    robustness?: RobustnessGate;
  };
  split: SplitPlan;
  precision?: string;
  generation_precision?: string;
  fidelity?: string;
  generation_quality?: string;
  quality?: string;
  model?: number;
  generation_model?: number;
  backtest_quality?: number;
  modelling_quality?: number;
  oos_pct: number;
  target_accepted: number;
  seed: number;
};

export type IndicatorDef = {
  id: string; label: string; category: string; description: string;
  params: { name: string; label: string; default: number | string; min: number; max: number; step: number; integer: boolean; choices: string[]; text?: boolean }[];
  outputs: { key: string; label: string; kind: string; levels: number[] }[];
  warmup: number; needs_volume: boolean;
};

export type CsvFile = {
  name: string;
  path: string;
  symbol: string | null;
  error: string | null;
  size_bytes: number;
  modified: string;
  imported: boolean;
  imported_rows: number | null;
  imported_at: string | null;
};

export type InstrumentInfo = {
  symbol: string;
  contract_size: number; pip_size: number; tick_size: number; digits: number;
  min_lot: number; lot_step: number;
  commission_per_lot: number; spread_pips: number; slippage_pips: number;
  swap_long_per_lot?: number; swap_short_per_lot?: number; swap_triple_day?: number;
  market_hours?: Record<string, string> | null;
  quote_currency: string; account_currency: string;
  conversion: "quote" | "inverse_price" | "static";
  conversion_rate: number; tick_value: number; source: string;
};

export type SymbolInfo = {
  symbol: string; source_file: string; rows: number; start_ts: string; end_ts: string;
  has_data?: boolean;
  has_source_data?: boolean;
  tz_assumed: string; imported_at: string;
  instrument?: InstrumentInfo;
  avg_spread?: number | null; avg_slippage?: number | null;
  quality: {
    rows: number; start: string; end: string; duplicate_rows: number; invalid_rows: number;
    gaps_over_1min: number; gaps_over_1day: number; inferred_tz: string;
    years: Record<string, number>; weekday_counts: Record<string, number>;
  };
  bar_caches?: { timeframe: string; rows: number; start_ts: string; end_ts: string }[];
};

export type Metrics = {
  trades: number; net_return: number; max_dd: number; return_dd: number;
  sharpe: number; stagnation_days: number; profit_factor: number;
  win_rate: number; avg_trade: number;
  t_score?: number; t_entry?: number; t_exit?: number;
};

export type StrategyRow = {
  strategy_id: string; run_id: string; spec_hash: string; symbol: string;
  timeframe: string; direction: string; score: number; correlation_max: number | null;
  nearest_id: string | null; trades: number; created_at: string;
  metrics_is: Metrics; metrics_oos: Metrics; robustness?: any;
};

export type RunInfo = {
  run_id: string; name?: string; status: string; attempts?: number; accepted?: number;
  target?: number; elapsed?: number; throughput?: number;
  funnel?: Record<string, number>; reasons?: Record<string, number>;
  config_hash?: string; data_fingerprint?: string;
  recent?: any[]; config?: Config; stats?: any; error?: string | null;
  created_at?: string; started_at?: string; finished_at?: string;
};

export type StrategyDetail = StrategyRow & {
  spec: any;
  rules: {
    long: string[]; short: string[]; exits: string[];
    exits_long: string[]; exits_short: string[];
    stop_loss: string; take_profit: string; trailing: string;
    orders: string; opposite_signal: string; max_bars: number;
  };
};

export type StressStageConfig = { enabled: boolean };
export type StressParameterStage = StressStageConfig & {
  rounds: number; perturb_min_pct: number; perturb_max_pct: number;
  max_sharpe_drop_pct: number; max_profit_factor_drop_pct: number;
  min_profitable_pct: number;
};
export type StressPriceCostStage = StressStageConfig & {
  rounds: number; noise_min_pct: number; noise_max_pct: number;
  max_sharpe_drop_pct: number; cost_multiplier_min: number;
  cost_multiplier_max: number; min_profitable_pct: number;
  baseline_slippage_pips: number | null;
  baseline_commission_per_lot: number | null;
};
export type StressShuffleStage = StressStageConfig & {
  rounds: number; p95_max_dd_multiple: number; p99_max_dd_multiple: number;
};
export type StressMonteCarloStage = StressStageConfig & {
  rounds: number; method: "block_bootstrap" | "garch";
  block_size: number; min_profitable_pct: number;
};
export type StressCrossMarketStage = StressStageConfig & {
  alternate_symbols: string[] | null; min_avg_profit_factor: number;
};
export type StressConfig = {
  source_run_id: string; bank_name: string | null; seed: number;
  strategy_ids: string[] | null;
  parameter: StressParameterStage; price_cost: StressPriceCostStage;
  shuffle: StressShuffleStage; monte_carlo: StressMonteCarloStage;
  cross_market: StressCrossMarketStage;
  skip_trades: StressStageConfig & { rounds: number; skip_pct: number; min_profitable_pct: number; max_median_sharpe_drop_pct: number };
  block_randomize: StressStageConfig & { rounds: number; block_size: number; min_profitable_pct: number; p95_max_dd_multiple: number };
  degrade_execution: StressStageConfig & { rounds: number; degrade_min_pct: number; degrade_max_pct: number; min_profitable_pct: number };
  start_bar: StressStageConfig & { rounds: number; max_sharpe_drop_pct: number; min_profitable_pct: number };
  spread_slippage: StressStageConfig & { rounds: number; spread_multiplier_max: number; slippage_multiplier_max: number; min_profitable_pct: number; min_median_profit_factor: number };
};
export type StressCheck = {
  name: string; value: number; threshold: number; op: string;
  unit?: string; passed: boolean;
};
export type StressStageResult = {
  stage: string; label: string; status: string; passed: boolean;
  tests_requested: number; tests_run: number; checks: StressCheck[];
  checks_passed: number; checks_total: number; pass_rate?: number;
  metrics: any; extra: any;
};
export type StressResult = {
  strategy_id: string; survival: boolean;
  stages: Record<string, StressStageResult>;
  tests_requested: number; tests_run: number; pass_rate: number;
  metrics: any; created_at?: string;
  metrics_is?: Metrics; metrics_oos?: Metrics; score?: number;
  symbol?: string; timeframe?: string; robustness?: any;
};
export type StressRun = {
  stress_id: string; name?: string; source_run_id?: string; status: string;
  strategies_total?: number; strategies_done?: number; survivors?: number;
  tests_requested?: number; tests_run?: number; stages_requested?: number;
  elapsed?: number; throughput?: number; bank_id?: string | null;
  error?: string | null;
  current?: {
    strategy_id?: string; index?: number; stage?: string | null;
    stage_index?: number; stage_tests_run?: number;
    stage_tests_requested?: number; stages_done?: number;
    tests_requested?: number; stopping?: boolean;
  } | null;
  recent?: any[]; results?: StressResult[]; config?: StressConfig;
  stats?: any; created_at?: string; started_at?: string; finished_at?: string;
};

export type BankInfo = {
  bank_id: string; name: string; source_run_id?: string; rob_id?: string;
  group?: string; needs_revalidation?: number; stale_symbols?: string[];
  count: number; created_at?: string; config?: any;
};

export type BankStrategy = {
  bank_id: string; strategy_id: string; source_run_id: string;
  symbol: string; timeframe: string; direction: string;
  metrics_is: Metrics; metrics_oos: Metrics;
  metrics_all: Record<string, { median: number; p05: number }>;
  score: number;
  created_at: string;
};

export type GenerationTemplate = {
  name: string;
  saved_at?: string;
  config: Config;
};

/* ------------------------------------------------------- mt5 parity runs */
export type Mt5ResultRow = {
  mt5_run_id?: string; strategy_id: string; symbol?: string; data_symbol?: string; timeframe?: string;
  status: string; verdict?: string | null; similarity?: number | null;
  summary?: any; parity?: any; error?: string | null;
};

export type Mt5Run = {
  mt5_run_id: string; name?: string; bank_id?: string | null; status: string;
  strategies_total?: number; strategies_done?: number;
  current?: { strategy_id?: string; stage?: string } | null;
  recent?: Mt5ResultRow[]; results?: Mt5ResultRow[];
  elapsed?: number; settings?: any; error?: string | null;
  stats?: any; created_at?: string;
};

export type Mt5Detail = Mt5ResultRow & { parity?: any; rules?: StrategyDetail["rules"] };

export type IndicatorParityOutput = {
  buffer: number; warmup_skipped?: number; compared: number; mismatches: number;
  max_abs_diff: number | null; mean_abs_diff: number | null;
  examples: { epoch?: number; time: string; python: number | null; mt5: number | null; diff: number | null }[];
  error: string | null; passed: boolean;
};

export type IndicatorParityResult = {
  passed: boolean; indicator: string; outputs: Record<string, IndicatorParityOutput>;
  output_buffers?: Record<string, number>; extra_buffers?: number[];
  python_bars: number; mt5_bars: number; common_bars: number;
  missing_in_mt5: number; missing_in_python: number;
  missing_in_mt5_examples?: string[]; missing_in_python_examples?: string[];
  warnings?: string[];
  abs_tol: number; rel_tol: number;
  symbol?: string; data_symbol?: string; timeframe?: string; from?: string; to?: string;
  params?: Record<string, unknown>; mt5_csv?: string; comparison_csv?: string | null;
};

export type IndicatorParityJob = {
  job_id: string; status: "queued" | "running" | "done" | "failed";
  created_at: number; started_at?: number | null; finished_at?: number | null;
  elapsed?: number | null; indicator: string; symbol: string; data_symbol?: string;
  timeframe: string; from_date: string; to_date: string; params: Record<string, unknown>;
  passed?: boolean | null; error?: string | null; log?: string;
  result?: IndicatorParityResult | null; comparison_csv?: string | null;
};

export type CoverageIndicator = { id: string; label: string; count: number };
export type CoverageShape = { shape: string; count: number };
export type CoverageRun = {
  run_id: string; name?: string | null; status: string; created_at?: string | null;
  accepted: number; tested: number; indicators: CoverageIndicator[];
  rule_shapes: CoverageShape[]; shape_count: number;
};
export type CoverageSummary = {
  limit: number; run_count: number; total_accepted: number;
  indicator_totals: CoverageIndicator[]; shape_totals: CoverageShape[];
  runs: CoverageRun[];
};
