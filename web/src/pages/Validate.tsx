import React from "react";
import { BankList, PageHeader } from "../components";
import type { RunInfo } from "../types";
import { StressPanel } from "./Stress";

/* The stress pipeline proves robustness inside our own engine.  The MT5
   Backtester is its own page: survivors are handed over from here with the
   "Send to MT5 backtester" button. */
export function ValidatePage({ runs, goBanks, initialStrategyId, initialStrategyIds, onSendToMt5 }: {
  runs: RunInfo[]; goBanks?: (bankId?: string) => void;
  initialStrategyId?: string;
  initialStrategyIds?: string[];
  onSendToMt5?: (ids: string[]) => void;
}) {
  return (
    <div className="page">
      <PageHeader title="Validate"
        description="Stress-test accepted strategies. Send survivors to the MT5 Backtester to check them in the real terminal." />
      <StressPanel runs={runs} goBanks={goBanks}
        initialStrategyId={initialStrategyId}
        initialStrategyIds={initialStrategyIds}
        onSendToMt5={onSendToMt5} />
      <BankList title="Databanks"
        subtitle="Delete databanks written by generation or by the stress pipeline. Deleting removes the bank and its stored equity and trades." />
    </div>
  );
}
