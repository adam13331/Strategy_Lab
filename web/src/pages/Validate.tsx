import React from "react";
import { BankList, PageHeader, Tabs } from "../components";
import type { RunInfo } from "../types";
import { StressPanel } from "./Stress";
import { Mt5BacktestPanel } from "./Mt5Backtest";

/* Two proofs live here: the stress pipeline (robustness of our own engine) and
   the MT5 parity backtester (does the real terminal agree with us). They answer
   different questions, so they get a tab each instead of one long page. */
export function ValidatePage({ runs, goBanks, initialStrategyId }: {
  runs: RunInfo[]; goBanks?: (bankId?: string) => void;
  initialStrategyId?: string;
}) {
  const [tab, setTab] = React.useState<"stress" | "mt5">("stress");
  // Strategies handed over from the stress verdicts: the MT5 tab opens with
  // exactly this selection already ticked.
  const [mt5Ids, setMt5Ids] = React.useState<string[] | undefined>(undefined);

  return (
    <div className="page">
      <PageHeader title="Validate"
        description="Stress-test accepted strategies, then check that the real MetaTrader 5 tester reproduces the same trades." />
      <Tabs
        tabs={[
          { id: "stress", label: "Stress pipeline" },
          { id: "mt5", label: "MT5 Backtester" },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "stress" && (
        <>
          <StressPanel runs={runs} goBanks={goBanks}
            initialStrategyId={initialStrategyId}
            onSendToMt5={(ids) => { setMt5Ids(ids); setTab("mt5"); }} />
          <BankList title="Databanks"
            subtitle="Delete databanks written by generation or by the stress pipeline. Deleting removes the bank and its stored equity and trades." />
        </>
      )}
      {tab === "mt5" && (
        <Mt5BacktestPanel goBanks={goBanks}
          initialStrategyId={initialStrategyId}
          initialStrategyIds={mt5Ids} />
      )}
    </div>
  );
}
