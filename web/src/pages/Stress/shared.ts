/* Stage keys and presentation helpers shared by the stress panels. */

export const head = (n: number) =>
  n.toLocaleString(undefined, { maximumFractionDigits: 0 });

export const BASE_STAGE_KEYS = [
  "parameter_sensitivity", "price_cost_sensitivity", "trade_shuffling",
  "monte_carlo", "cross_market_validation",
] as const;

export const OPTIONAL_STAGE_KEYS = [
  "trade_skipping", "block_randomization", "execution_degradation",
  "starting_bar", "spread_slippage",
] as const;

export const STAGE_KEYS = [...BASE_STAGE_KEYS, ...OPTIONAL_STAGE_KEYS];

export const STAGE_SHORT: Record<string, string> = {
  parameter_sensitivity: "Params",
  price_cost_sensitivity: "Price / cost",
  trade_shuffling: "Sequence",
  monte_carlo: "Monte Carlo",
  cross_market_validation: "Cross-market",
  trade_skipping: "Skip trades",
  block_randomization: "Blocks",
  execution_degradation: "Degrade",
  starting_bar: "Start bar",
  spread_slippage: "Spread/slip",
};

export function stageTone(
  status?: string,
): "good" | "bad" | "warn" | "neutral" | "accent" {
  if (status === "passed") return "good";
  if (status === "failed") return "bad";
  if (status === "stopped") return "warn";
  return "neutral";
}
