# ─────────────────────────────────────────────────────────────────────────────
#  scheduler.py  —  Runs the algo automatically every trading day
#
#  Run this file ONCE on your VPS and leave it forever:
#    python scheduler.py
#
#  What it does:
#    - Runs Monday to Friday only
#    - Skips NSE holidays automatically
#    - Waits until ALGO_START_TIME every morning
#    - Runs main.py logic directly
#    - After market close, waits for next trading day
# ─────────────────────────────────────────────────────────────────────────────

import time
from datetime import datetime, date, timedelta
import subprocess
import sys
import os
import builtins
import functools

# Make sure we run from the correct directory (where all algo files are)
os.chdir(os.path.dirname(os.path.abspath(__file__)))

# Fix Windows terminal — force UTF-8 and unbuffered output
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except AttributeError:
        pass

# Force unbuffered output — prints appear immediately in PowerShell
_print = builtins.print
print = functools.partial(_print, flush=True)

# ── Mirror all output to a daily log file ────────────────────────────────────
# Without this, anything we print is lost the moment the terminal is cleared
# or closed. setup_file_logging installs a tee on stdout/stderr so every line
# is also appended to logs/YYYY-MM-DD.log in real time.
import logger_setup
_log_path = logger_setup.setup_file_logging()
print(f"[LOG] Mirroring all output to: {_log_path}")

# ── NSE Holidays 2025-2026 ────────────────────────────────────────────────────
# Add any missing holidays here
NSE_HOLIDAYS = {
    # 2025  
    date(2025, 1, 26),   # Republic Day
    date(2025, 2, 26),   # Mahashivratri
    date(2025, 3, 14),   # Holi
    date(2025, 3, 31),   # Id-Ul-Fitr
    date(2025, 4, 10),   # Shri Ram Navami
    date(2025, 4, 14),   # Dr. Ambedkar Jayanti
    date(2025, 4, 18),   # Good Friday
    date(2025, 5, 1),    # Maharashtra Day
    date(2025, 8, 15),   # Independence Day
    date(2025, 8, 27),   # Ganesh Chaturthi
    date(2025, 10, 2),   # Gandhi Jayanti
    date(2025, 10, 2),   # Dussehra
    date(2025, 10, 20),  # Diwali Laxmi Pujan
    date(2025, 10, 21),  # Diwali Balipratipada
    date(2025, 11, 5),   # Prakash Gurpurb
    date(2025, 12, 25),  # Christmas
    # 2026
    date(2026, 1, 26),   # Republic Day
    date(2026, 3, 20),   # Holi
    date(2026, 4, 3),    # Good Friday
    date(2026, 4, 14),   # Dr. Ambedkar Jayanti
    date(2026, 5, 1),    # Maharashtra Day
    date(2026, 8, 15),   # Independence Day
    date(2026, 10, 2),   # Gandhi Jayanti
    date(2026, 11, 14),  # Diwali
    date(2026, 12, 25),  # Christmas
}


def is_trading_day(d: date = None) -> bool:
    if d is None:
        d = date.today()
    if d.weekday() >= 5:       # Saturday=5, Sunday=6
        return False
    if d in NSE_HOLIDAYS:
        return False
    return True


def next_trading_day(from_date: date) -> date:
    d = from_date
    while True:
        d = date.fromordinal(d.toordinal() + 1)
        if is_trading_day(d):
            return d


def seconds_until(hour: int, minute: int) -> float:
    now = datetime.now()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        # timedelta handles month/year rollover correctly (day=32 would crash)
        target = target + timedelta(days=1)
    return (target - now).total_seconds()


def run_algo():
    """Runs the algo by calling main.py in a subprocess."""
    print(f"\n{'='*60}")
    print(f"  [START] Starting algo — {datetime.now().strftime('%d-%b-%Y %H:%M:%S')}")
    print(f"{'='*60}\n")

    # Subprocess (not `import main`) is intentional:
    #   1. Every run starts with a clean Python process — no stale globals,
    #      no leaked WebSocket connections, no accumulated memory.
    #   2. config.py reads the token file at import time. A fresh subprocess
    #      guarantees it imports AFTER auto_login wrote the new token, even
    #      if the scheduler has been running for weeks.
    #   3. A crash in main.py can't kill the scheduler — we just see a
    #      non-zero exit code and wait for the next trading day.
    result = subprocess.run(
        [sys.executable, "main.py"],
        cwd=os.path.dirname(os.path.abspath(__file__))
    )

    print(f"\n  [OK] Algo finished — exit code: {result.returncode}")


def main():
    print("-"*60)
    print("  [CAL] DHAN ALGO SCHEDULER — Running forever")
    print("  Runs Mon-Fri, skips NSE holidays")
    print("  Press Ctrl+C to stop")
    print("-"*60)

    while True:
        today = date.today()
        now   = datetime.now()

        if not is_trading_day(today):
            next_day = next_trading_day(today)
            print(f"\n  [PAUSE]  Today ({today.strftime('%A %d-%b')}) is not a trading day.")
            print(f"  [WAIT] Next trading day: {next_day.strftime('%A %d-%b-%Y')}")
            # Sleep until midnight then recheck
            secs = seconds_until(0, 1)
            print(f"  [SLEEP] Sleeping {int(secs//3600)}h {int((secs%3600)//60)}m until midnight...")
            time.sleep(secs)
            continue

        # It's a trading day — generate fresh token first, then read config
        print(f"  [TOKEN] Generating fresh Dhan access token...")
        import auto_login as _al
        token = _al.generate_token()
        if not token:
            token = _al.load_token()
            if not token:
                print("  [ERROR] Could not get access token — retrying in 60s")
                time.sleep(60)
                continue
            print("  [WARN] Using last saved token")

        # Read start time from config — do this ONCE and keep for sleep calc later
        import config as _cfg
        _t = _cfg.ALGO_START_TIME.split(":")
        start_hour, start_min = int(_t[0]), int(_t[1])
        # Reload now/today after token generation (may have taken time)
        now   = datetime.now()
        today = date.today()

        start_dt = now.replace(hour=start_hour, minute=start_min, second=0, microsecond=0)
        end_dt   = now.replace(hour=15, minute=30, second=0, microsecond=0)

        if now < start_dt:
            secs = (start_dt - now).total_seconds()
            print(f"\n  [WAIT] Trading day. Waiting until {start_hour}:{start_min:02d}...")
            print(f"  [SLEEP] Sleeping {int(secs//3600)}h {int((secs%3600)//60)}m {int(secs%60)}s")
            time.sleep(secs)
            run_algo()

        elif now < end_dt:
            # Between start and market close — run now (missed start time)
            print(f"\n  [TIME] Already past {start_hour}:{start_min:02d} — running algo now...")
            run_algo()

        else:
            # Market closed for today
            print(f"\n  [CLOSED] Market closed for today ({today.strftime('%d-%b-%Y')})")

        # After algo finishes — ALWAYS sleep until NEXT trading day
        # Never run again same day even if algo finished early
        next_day = next_trading_day(today)

        print(f"\n  [OK] Done for today. Next trading day: {next_day.strftime('%A %d-%b-%Y')}")

        # Sleep until next trading day start time
        next_run = datetime.combine(next_day, datetime.min.time()).replace(
            hour=start_hour, minute=start_min
        )
        secs = (next_run - datetime.now()).total_seconds()

        # Safety — if still negative, go one more day forward
        if secs <= 0:
            next_day = next_trading_day(next_day)
            next_run = datetime.combine(next_day, datetime.min.time()).replace(
                hour=start_hour, minute=start_min
            )
            secs = (next_run - datetime.now()).total_seconds()

        hours = int(secs // 3600)
        mins  = int((secs % 3600) // 60)
        print(f"  [SLEEP] Sleeping until {next_run.strftime('%d-%b %H:%M')}  ({hours}h {mins}m)")
        time.sleep(secs)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\n  [STOP] Scheduler stopped by user.")