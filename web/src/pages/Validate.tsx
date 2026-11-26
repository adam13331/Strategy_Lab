import React from "react";
import { BankList, PageHeader } from "../components";
import type { RunInfo } from "../types";
import { StressPanel } from "./Stress";

/* Validation is the stress pipeline only. The page is tabbed like Generate, so
   configuration, past runs and per-strategy verdicts each get their own view
   instead of one long scroll. */
export function ValidatePage({ runs, goBanks, initialStrategyId }: {
  runs: RunInfo[]; goBanks?: (bankId?: string) => void;
  initialStrategyId?: string;
}) {
  return (
    <div className="page">
      <PageHeader title="Validate"
        description="Stress-test accepted strategies: parameter sensitivity, price and cost changes, trade shuffling, Monte Carlo paths and cross-market checks." />
      <StressPanel runs={runs} goBanks={goBanks}
        initialStrategyId={initialStrategyId} />
      <BankList title="Databanks"
        subtitle="Delete databanks written by generation or by the stress pipeline. Deleting removes the bank and its stored equity and trades." />
    </div>
  );
}
