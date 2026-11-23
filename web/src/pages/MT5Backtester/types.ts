export const FOLDER_KEY = "sqx.mt5.folder";
export const LOGIN_KEY = "sqx.mt5.login";
export const SERVER_KEY = "sqx.mt5.server";

export type Part = { ok: boolean; path: string | null };
export type Check = {
  path: string;
  exists: boolean;
  ok: boolean;
  terminal: Part;
  metaeditor: Part;
  mql5: { ok: boolean; path: string | null; candidates: string[] };
  experts: { ok: boolean; path: string | null; target: string | null };
  indicators: {
    ok: boolean; path: string | null; folder: string;
    expected: number; found: number; missing: string[];
  };
  symbols: string[];
  notes: string[];
};

export type BuildResult = {
  strategy_id: string;
  file: string | null;
  expert: string | null;
  compiled: boolean;
  errors: number | null;
  warnings: number | null;
  log: string;
  error: string | null;
};

export type PortfolioResult = {
  check: Check;
  file: string | null;
  expert: string | null;
  strategies: string[];
  compiled: boolean;
  errors: number | null;
  warnings: number | null;
  log: string;
  error: string | null;
};

export type TesterResult = {
  strategy_id: string; expert: string; symbol: string; symbol_known: boolean;
  timeframe: string; model: number; from: string; to: string;
  config: string; report: string; report_ready: boolean;
  compiled: boolean; launched: boolean; pid: number | null; note: string | null;
  error?: string | null; account?: string; launch_id?: string;
  launch_status?: "none" | "starting" | "running" | "failed" | "exited";
};

export type TesterLaunch = {
  launch_id: string; status: string; error?: string | null;
  note?: string | null; exit_code?: number | null;
};

export type CompareRow = {
  key: string; label: string; sqx: number | null; mt5: number | null;
  ratio: number | null; similarity: number | null; within: boolean;
};
export type Compare = {
  ready: boolean; message?: string | null; report: string;
  baseline: "is" | "oos" | "window";
  rows: CompareRow[]; similar_count: number; compared: number; threshold: number;
  mt5: Record<string, number | null>;
};

export const QUALITY: { value: number; label: string }[] = [
  { value: 0, label: "Every tick" },
  { value: 1, label: "1 minute OHLC" },
  { value: 2, label: "Open prices only" },
  { value: 3, label: "Math calculations" },
  { value: 4, label: "Every tick based on real ticks" },
];
