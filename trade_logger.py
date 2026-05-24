# ─────────────────────────────────────────────────────────────────────────────
#  trade_logger.py  —  Saves every trade to trades.csv
# ─────────────────────────────────────────────────────────────────────────────

import csv
import glob
import os
import time
from datetime import datetime

TRADE_LOG_FILE = "trades.csv"

# Retry settings for the common "trades.csv is open in Excel → file locked"
# case on Windows. PermissionError [Errno 13] is what we see when this
# happens. We retry a few times so the user has a window to close Excel.
# If still locked, we fall back to a unique pending file so the trade is
# NEVER silently lost.
_LOCK_RETRY_ATTEMPTS = 6
_LOCK_RETRY_GAP_SEC  = 2.0

COLUMNS = [
    "date",
    "day",            # weekday name (Monday, Tuesday, …) — useful for
                      # spotting day-of-week patterns in P&L analysis
    "entry_time",
    "exit_time",
    "symbol",
    "signal",
    "entry_price",
    "exit_price",
    "quantity",
    "buying_power",
    "gross_pnl",
    "max_profit_reached",  # peak unrealized PnL seen during the trade.
                           # On a loss (gross_pnl < 0), shows how much we
                           # were UP before the trade reversed — helps
                           # evaluate whether a trailing SL or earlier
                           # target would have saved the trade.
    "exit_reason",
]


def _clean(text: str) -> str:
    """Remove emojis and non-ASCII characters for Windows CSV compatibility."""
    return text.encode("ascii", errors="ignore").decode("ascii").strip()


def _ensure_file():
    if not os.path.exists(TRADE_LOG_FILE):
        with open(TRADE_LOG_FILE, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            writer.writeheader()


def log_trade(position: dict, exit_price: float, exit_reason: str):
    _ensure_file()

    now        = datetime.now()
    entry_p    = position.get("entry_price", 0)
    qty        = position.get("quantity", 0)
    signal     = position.get("signal", "")
    entry_time = position.get("entry_time", "N/A")

    if signal == "LONG":
        gross_pnl = round((exit_price - entry_p) * qty, 2)
    else:
        gross_pnl = round((entry_p - exit_price) * qty, 2)

    buying_power = round(entry_p * qty, 2)

    # Clean reason — remove emojis for CSV
    reason_clean = _clean(exit_reason)
    if not reason_clean:
        if "TARGET" in exit_reason.upper():
            reason_clean = "TARGET_HIT"
        elif "SL" in exit_reason.upper():
            reason_clean = "SL_HIT"
        else:
            reason_clean = "TIME_EXIT"

    # Peak PnL tracked tick-by-tick in monitor._check_sl_tp. Fallback to
    # realized gross_pnl if the monitor never saw a tick (e.g. trade was
    # force-exited at 15:15 before any tick arrived).
    max_profit_reached = round(position.get("max_pnl", gross_pnl), 2)

    row = {
        "date"              : now.strftime("%d-%m-%Y"),
        "day"               : now.strftime("%A"),       # e.g. "Monday", "Friday"
        "entry_time"        : entry_time,
        "exit_time"         : now.strftime("%H:%M:%S"),
        "symbol"            : position.get("symbol", ""),
        "signal"            : signal,
        "entry_price"       : entry_p,
        "exit_price"        : exit_price,
        "quantity"          : qty,
        "buying_power"      : buying_power,
        "gross_pnl"         : gross_pnl,
        "max_profit_reached": max_profit_reached,
        "exit_reason"       : reason_clean,
    }

    # ── Write the row ─────────────────────────────────────────────────────
    # PermissionError happens when trades.csv is open in Excel (most common)
    # or any other process holds an exclusive lock. We retry several times
    # to give the user a chance to close it; if still locked, we write to
    # a uniquely-named fallback file so the trade record is never lost.
    # The fallback file can be merged into trades.csv later by hand or
    # with a small concat script.
    if _append_row_with_retry(row):
        print(f"  Trade logged -> trades.csv | {position.get('symbol')} Rs.{gross_pnl:+.2f} [{reason_clean}]")
    else:
        fallback = _write_fallback(row)
        print(f"  ⚠️  trades.csv was locked — wrote trade to fallback file: {fallback}")
        print(f"     Close Excel and merge this row into trades.csv manually.")


def _append_row_with_retry(row: dict) -> bool:
    """
    Tries to append `row` to trades.csv, retrying on PermissionError.
    Returns True on success, False if all retries failed (caller should
    then write to a fallback location so the trade isn't lost).
    """
    last_err = None
    for attempt in range(1, _LOCK_RETRY_ATTEMPTS + 1):
        try:
            with open(TRADE_LOG_FILE, "a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=COLUMNS)
                writer.writerow(row)
            return True
        except PermissionError as e:
            last_err = e
            if attempt < _LOCK_RETRY_ATTEMPTS:
                print(
                    f"  ⚠️  trades.csv is locked (likely open in Excel). "
                    f"Retry {attempt}/{_LOCK_RETRY_ATTEMPTS - 1} in "
                    f"{_LOCK_RETRY_GAP_SEC}s — please close Excel."
                )
                time.sleep(_LOCK_RETRY_GAP_SEC)
        except Exception as e:
            # Any other write error: fail fast, no point retrying.
            print(f"  ❌ Unexpected error writing trade: {type(e).__name__}: {e}")
            return False
    print(f"  ❌ Could not write to trades.csv after {_LOCK_RETRY_ATTEMPTS} attempts: {last_err}")
    return False


def _write_fallback(row: dict) -> str:
    """
    Writes `row` to a unique pending file named trades_pending_<ts>.csv.
    This file will never collide with anything else, so the write should
    always succeed. User can manually merge into trades.csv afterwards.
    """
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    fallback_path = f"trades_pending_{ts}_{row.get('symbol', 'UNKNOWN')}.csv"
    try:
        with open(fallback_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerow(row)
        return fallback_path
    except Exception as e:
        # Truly unrecoverable — at least dump the row to stdout so it ends
        # up in the daily log file (logger_setup mirrors stdout to disk).
        print(f"  ❌ Even the fallback write failed: {e}")
        print(f"  📋 Trade record (copy this to trades.csv manually):")
        print(f"     {row}")
        return "<NONE — see daily log for raw row>"


def today_gross_pnl() -> float:
    """
    Sums gross_pnl of every trade logged TODAY in trades.csv.
    Returns 0.0 if the file doesn't exist or has no rows for today.

    Used by main.py to decide whether to run the second (loss-recovery)
    phase — phase 2 only runs when this returns a negative number.
    """
    if not os.path.exists(TRADE_LOG_FILE):
        return 0.0
    today = datetime.now().strftime("%d-%m-%Y")
    total = 0.0
    with open(TRADE_LOG_FILE, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("date") == today:
                try:
                    total += float(row.get("gross_pnl", 0))
                except (ValueError, TypeError):
                    pass   # skip malformed rows rather than crash
    return round(total, 2)


# ─── Startup self-healing helpers ────────────────────────────────────────────
#
# These are called once when the algo boots, BEFORE any trade fires.
#   1. is_trades_csv_writable()  → loud warning if Excel still has the file open
#   2. merge_pending_files()     → vacuums leftover trades_pending_*.csv files
#                                  back into trades.csv so the user doesn't
#                                  have to merge by hand each morning.
# ─────────────────────────────────────────────────────────────────────────────

def is_trades_csv_writable() -> bool:
    """
    Returns True if trades.csv can be opened for append right now.
    Returns False if it's locked (e.g. open in Excel) or otherwise unwritable.

    Doesn't actually write anything — just opens and immediately closes
    in append mode, which on Windows is enough to detect an exclusive lock.
    Creates the file with the header if missing, so a brand-new install
    isn't reported as "locked".
    """
    _ensure_file()
    try:
        with open(TRADE_LOG_FILE, "a", encoding="utf-8"):
            pass
        return True
    except PermissionError:
        return False
    except Exception:
        # Any other error — treat as "not safely writable" so we warn.
        return False


def merge_pending_files() -> int:
    """
    Merges every trades_pending_*.csv file into trades.csv (in chronological
    order based on filename — fallback timestamps are part of the name).
    Deletes each pending file ONLY if all of its rows merged successfully.

    Returns the number of rows merged across all files.

    Safe to call repeatedly — if trades.csv is locked, pending files are
    left untouched and we'll try again on the next algo startup.
    """
    pending_files = sorted(glob.glob("trades_pending_*.csv"))
    if not pending_files:
        return 0

    print(f"[MERGE] Found {len(pending_files)} pending trade file(s) — merging into trades.csv")

    _ensure_file()
    total_merged = 0

    for pf in pending_files:
        # Read all rows from the pending file first so we know what we're
        # appending. If reading itself fails, we leave the file alone and
        # report the error.
        try:
            with open(pf, encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except Exception as e:
            print(f"[MERGE] ⚠️  Could not read {pf}: {e} — skipping")
            continue

        if not rows:
            # Empty pending file — just delete it. Nothing to merge.
            try:
                os.remove(pf)
                print(f"[MERGE] Removed empty file: {pf}")
            except Exception:
                pass
            continue

        # Append every row using the same retry-on-lock logic as live
        # logging. If ANY row fails, abort this file (keep it on disk so
        # we retry tomorrow) — partial merging would risk duplicate rows.
        all_ok = True
        for row in rows:
            if not _append_row_with_retry(row):
                all_ok = False
                print(f"[MERGE] ⚠️  trades.csv still locked — keeping {pf} for next startup")
                break

        if all_ok:
            try:
                os.remove(pf)
                total_merged += len(rows)
                symbols = ", ".join(r.get("symbol", "?") for r in rows)
                print(f"[MERGE] Merged {len(rows)} row(s) [{symbols}] from {pf}")
            except Exception as e:
                print(f"[MERGE] ⚠️  Rows merged but couldn't delete {pf}: {e}")

    if total_merged:
        print(f"[MERGE] Total rows merged: {total_merged}")
    return total_merged