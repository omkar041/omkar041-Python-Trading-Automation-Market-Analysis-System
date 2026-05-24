# ─────────────────────────────────────────────────────────────────────────────
#  logger_setup.py  —  Mirror all stdout/stderr to a daily log file
#
#  WHY: PowerShell terminal output is lost the moment the window is cleared
#       or closed. We need an on-disk copy of every print() so we can
#       review past ticks, recover max_profit data, debug crashes, etc.
#
#  HOW: Wraps sys.stdout and sys.stderr in a "Tee" that writes to BOTH the
#       original stream AND a daily log file (logs/YYYY-MM-DD.log).
#       The terminal still shows live output as before; an exact copy lands
#       in the log file in real time (line-buffered, flushed each write).
#
#  USAGE: scheduler.py and main.py both call setup_file_logging() at the
#         very top of their startup. They run as separate processes (main
#         is a subprocess of scheduler), so each must install its own Tee.
#         Both append to the same daily file → one log per trading day.
# ─────────────────────────────────────────────────────────────────────────────

import os
import sys
from datetime import datetime


class _Tee:
    """Writes one stream of data to multiple destinations (stdout + file)."""

    def __init__(self, *streams):
        self.streams = streams

    def write(self, data):
        for s in self.streams:
            try:
                s.write(data)
            except Exception:
                # Never crash the algo because of a logging hiccup
                pass

    def flush(self):
        for s in self.streams:
            try:
                s.flush()
            except Exception:
                pass

    def isatty(self):
        # Delegate to the real terminal so libraries that check for a TTY
        # (color output, progress bars) still behave correctly.
        try:
            return self.streams[0].isatty()
        except Exception:
            return False


# Module-level so the file handle stays alive for the whole process.
# Also lets us no-op if setup is called twice (would otherwise double-wrap
# stdout and write each line to the file twice).
_log_file_handle = None


def setup_file_logging(log_dir: str = "logs") -> str:
    """
    Installs the stdout/stderr → file mirror.
    Idempotent: a second call is a no-op.
    Returns the path of the log file being written to.
    """
    global _log_file_handle
    if _log_file_handle is not None:
        return _log_file_handle.name

    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(
        log_dir,
        datetime.now().strftime("%Y-%m-%d") + ".log"
    )

    # Append mode: scheduler logs banners first, then runs main.py as a
    # subprocess which appends its own ticks/exits to the SAME file. So a
    # single daily file contains the full chronological run.
    #
    # buffering=1 = line-buffered so every print() flushes to disk immediately
    # (no risk of losing the last few hundred ticks if Python crashes).
    #
    # errors='replace' so an odd byte never crashes the algo mid-trade.
    _log_file_handle = open(
        log_path, "a", encoding="utf-8", errors="replace", buffering=1
    )

    # Visible separator so it's easy to find where each process run starts
    # when scrolling through a long daily log.
    _log_file_handle.write(
        f"\n{'='*70}\n"
        f"  [LOG START] {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  "
        f"pid={os.getpid()}\n"
        f"{'='*70}\n"
    )
    _log_file_handle.flush()

    sys.stdout = _Tee(sys.stdout, _log_file_handle)
    sys.stderr = _Tee(sys.stderr, _log_file_handle)

    return log_path
