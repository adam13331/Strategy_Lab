"""MetaTrader 5 integration.

Finds a local terminal installation (including Wine setups on Linux), checks the
MQL5 data folder and the pasted SQX indicators, exports strategy-bank strategies
as EAs, compiles them with MetaEditor and prepares strategy-tester runs with the
chosen symbol and timeframe.

The implementation is split by concern: ``terminal`` locates the installation,
``paths`` holds the Wine/path helpers, ``compile`` writes and compiles the
sources, ``report`` parses the tester report and ``tester`` prepares a run.
"""

from .terminal import *  # noqa: F401,F403
from .report import *  # noqa: F401,F403
from .paths import *  # noqa: F401,F403
from .compile import *  # noqa: F401,F403
from .tester import *  # noqa: F401,F403

__all__ = [
    "TERMINAL_NAMES",
    "METAEDITOR_NAMES",
    "_resolve",
    "_find_exe",
    "_mql5_candidates",
    "_pick_mql5",
    "_scan_symbols",
    "_scan_indicators",
    "check_terminal",
    "_RowParser",
    "_html_rows",
    "_row_value",
    "_to_float",
    "_numbers",
    "_percent",
    "parse_tester_report",
    "report_path",
    "_find_report",
    "_similarity",
    "_epoch_utc",
    "compare_with_sqx",
    "_win_path",
    "_needs_win_paths",
    "_cfg_path",
    "_tool_path",
    "_wine_prefix",
    "_wine_env",
    "_short_win_path",
    "_run_tool",
    "_read_text",
    "_count",
    "compile_ea",
    "_file_stem",
    "journal_name",
    "find_journal",
    "export_strategies",
    "export_portfolio",
    "TF_ENUM_VALUE",
    "_LAUNCHES",
    "_LAUNCH_LOCK",
    "_mt5_date",
    "_launch_terminal",
    "_watch_launch",
    "launch_status",
    "_log_text",
    "_newest_log",
    "_ACCOUNT_HINT",
    "_journal_dirs",
    "_journal_offsets",
    "_journal_since",
    "_tester_start_failure",
    "run_in_tester",
]
