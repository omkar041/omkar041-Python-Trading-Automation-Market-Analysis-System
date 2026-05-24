# ─────────────────────────────────────────────────────────────────────────────
#  main.py  —  Algo orchestrator
#
#  Run this file:  python main.py
#
#  NEW FLOW (Market Order + WebSocket monitor):
#    1. Wait until ALGO_START_TIME (09:25)
#    2. Run screener once → get top mover(s)
#    3. Check signal (VWT + Supertrend)
#    4. If signal → place MARKET entry order
#    5. Get actual fill price from order API
#    6. Recalculate SL/TP based on actual fill
#    7. Start WebSocket monitor → watches live ticks
#    8. On every tick: if SL hit → exit MARKET | if TP hit → exit MARKET
#    9. At 15:15 → force exit anything still open
# ─────────────────────────────────────────────────────────────────────────────

import time
from datetime import datetime

# ── File logging: mirror stdout/stderr to logs/YYYY-MM-DD.log ────────────────
# Set up FIRST, before any other module that prints, so we don't miss the
# first few lines (auto-login banners, screener init, etc.). Both scheduler
# and main.py append to the same daily file, giving one chronological log.
import logger_setup
logger_setup.setup_file_logging()

# ── Auto-login: load token (scheduler already generated it) ──────────────────
# IMPORTANT: This block MUST run before any `import config` / `import login`.
# config.py reads access_token.txt at import time and bakes it into HEADERS
# and WS_URL. If we import those before the token file exists, everything
# downstream uses an empty token and Dhan rejects every request.
import auto_login
token = auto_login.load_token()
if not token:
    # If no saved token, generate now (direct run without scheduler)
    print("  No saved token found — generating now...")
    token = auto_login.generate_token()
    if not token:
        raise RuntimeError("❌ Could not get access token. Check TOTP secret and PIN.")

import config
import screener
import strategy
import broker
from monitor import TickMonitor
import telegram_notify
import trade_logger


# ─── STARTUP SELF-HEALING ────────────────────────────────────────────────────
# Two checks that run BEFORE any trade fires, so the user always boots into
# a clean state:
#   1) Vacuum any leftover trades_pending_*.csv files from past runs back
#      into trades.csv — these accumulate when Excel was open during a prior
#      run, and merging them at startup means the user never has to do it
#      by hand.
#   2) Check that trades.csv is currently writable. If not, scream now —
#      the user has 2+ hours until 10:30 to close Excel, so warning at
#      startup is the right time. Without this check the warning only
#      shows up when a trade tries to write, which is too late to fix.
# ─────────────────────────────────────────────────────────────────────────────

print(f"\n{'─'*64}")
print(f"  STARTUP CHECKS")
print(f"{'─'*64}")

trade_logger.merge_pending_files()

if trade_logger.is_trades_csv_writable():
    print(f"[OK] trades.csv is writable — ready to log new trades.")
else:
    print(f"\n  ⚠️  ⚠️  ⚠️   WARNING: trades.csv IS LOCKED   ⚠️  ⚠️  ⚠️")
    print(f"  Something else has the file open (most likely Excel).")
    print(f"  CLOSE IT NOW — otherwise every trade today will end up in a")
    print(f"  trades_pending_*.csv fallback file and you'll have to merge")
    print(f"  them manually (or wait for the next startup auto-merge).")
    print(f"  ⚠️  ⚠️  ⚠️                                  ⚠️  ⚠️  ⚠️\n")

print(f"{'─'*64}\n")


# ─── POSITION TRACKER ─────────────────────────────────────────────────────────
# {
#   "symbol"       : "GUJARATGAS",
#   "security_id"  : "1232",
#   "signal"       : "LONG" | "SHORT",
#   "entry_price"  : 429.4,      ← updated to actual fill price
#   "quantity"     : 582,
#   "sl_price"     : 422.77,
#   "target_price" : 442.63,
#   "last_ltp"     : 429.4,
#   "pnl"          : 0.0,
#   "status"       : "FILLED" | "CLOSED"
# }

active_positions: list[dict] = []


# ─── HELPERS ──────────────────────────────────────────────────────────────────

def _now_str() -> str:
    return datetime.now().strftime("%H:%M:%S")

def _current_time() -> datetime:
    return datetime.now()

def _parse_time(t_str: str) -> datetime:
    t = datetime.strptime(t_str, "%H:%M")
    return _current_time().replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)


# ─── WAIT FOR START TIME ──────────────────────────────────────────────────────

def wait_for_start():
    target = _parse_time(config.ALGO_START_TIME)
    now    = _current_time()

    if now >= target:
        print(f"  ⏰ Already past {config.ALGO_START_TIME} — starting immediately.")
        return

    wait_secs = (target - now).total_seconds()
    print(f"\n  ⏳ Waiting until {config.ALGO_START_TIME}...")
    print(f"     Now     : {now.strftime('%H:%M:%S')}")
    print(f"     Waiting : {int(wait_secs // 60)}m {int(wait_secs % 60)}s\n")

    while _current_time() < target:
        time.sleep(5)

    print(f"  🟢 [{_now_str()}] Start time reached.\n")


# ─── ENTRY PHASE ──────────────────────────────────────────────────────────────

def run_entries():
    print(f"\n{'═'*64}")
    print(f"  ENTRY PHASE  [{_now_str()}]")
    print(f"{'═'*64}")

    # Check MAX_ENTRY_TIME — if already past it, skip
    if _current_time() >= _parse_time(config.MAX_ENTRY_TIME):
        print(f"  ⚠️  Already past MAX_ENTRY_TIME ({config.MAX_ENTRY_TIME}) — no entries today.")
        return

    print("\n  📡 Running screener...")
    stocks = screener.get_top_movers()

    if not stocks:
        print("  ⚠️  No stocks qualified. Nothing to trade today.")
        return

    # ── TWO-PASS DESIGN ───────────────────────────────────────────────────
    # Pass 1 (below): check signals for every qualifying stock. Only the
    #                 ones with a real LONG/SHORT signal will be traded.
    # Pass 2 (later): size qty + SL/TP based on the count of stocks that
    #                 ACTUALLY have signals (not just the screener count).
    #
    # Why two passes?
    # If the screener returns 2 stocks but only 1 has a signal, the
    # traded stock should get FULL capital + SINGLE_STOCK risk limits —
    # not half the capital with split risk. Sizing before signal-check
    # would wrongly allocate 50% buying power and half the loss/target
    # even though only one position will exist.
    # ──────────────────────────────────────────────────────────────────────

    print("\n  🔍 Pass 1: checking signals for all qualifying stocks...")
    tradeable = []    # stocks whose signal fired
    for stock in stocks:
        symbol      = stock["symbol"]
        security_id = stock["security_id"]

        signal, _ = strategy.get_signal(security_id)
        if signal == "NO SIGNAL":
            print(f"  ⏭️  [{symbol}] No signal — skipping.")
            continue

        stock["signal"] = signal     # attach for Pass 2
        tradeable.append(stock)

    if not tradeable:
        print("\n  ⚠️  No stocks have tradeable signals. Nothing to trade today.")
        return

    num_stocks = len(tradeable)   # ← ACTUAL count to be traded, not screener count

    # Two distinct risk regimes:
    #   1 stock  → full capital on one bet. Uses SINGLE_STOCK_* limits
    #              which are TIGHTER (₹1000 SL) because buying power is 2x.
    #   2 stocks → capital split 50/50. Uses DAILY_* limits split evenly
    #              (₹1250 SL each) to keep total daily exposure capped.
    # NOTE: monitor.py's update_position_entry() has the same branch —
    # both sides must stay in sync or SL/TP will be wrong after fill.
    if num_stocks == 1:
        per_stock_loss   = config.SINGLE_STOCK_LOSS_LIMIT
        per_stock_target = config.SINGLE_STOCK_TARGET
    else:
        per_stock_loss   = config.DAILY_LOSS_LIMIT / num_stocks
        per_stock_target = config.DAILY_TARGET      / num_stocks

    print(f"\n  📊 Pass 2: {num_stocks} stock(s) will be traded")
    print(f"  ├─ Capital per stock    : ₹{config.DEPLOYED_CAPITAL / num_stocks:,.0f}")
    print(f"  ├─ Buying power / stock : ₹{(config.DEPLOYED_CAPITAL / num_stocks) * config.LEVERAGE:,.0f}")
    print(f"  ├─ Per-stock loss limit : ₹{per_stock_loss:.0f}  {'(single stock mode)' if num_stocks == 1 else '(split mode)'}")
    print(f"  └─ Per-stock target     : ₹{per_stock_target:.0f}\n")

    for stock in tradeable:
        symbol      = stock["symbol"]
        security_id = stock["security_id"]
        signal      = stock["signal"]    # attached in Pass 1

        # Check MAX_ENTRY_TIME again for each stock
        if _current_time() >= _parse_time(config.MAX_ENTRY_TIME):
            print(f"  ⚠️  [{symbol}] MAX_ENTRY_TIME reached — no more entries.")
            break

        ltp = broker.get_ltp(security_id)
        if ltp is None:
            print(f"  ❌ [{symbol}] Could not fetch LTP — skipping.\n")
            continue

        qty = broker.calculate_quantity(ltp, num_stocks)

        # Calculate SL/TP using your formula
        # (These are estimates — will be recalculated after actual fill)
        sl_price, tgt_price = broker.calculate_sl_target(
            signal, ltp, qty, per_stock_loss, per_stock_target
        )

        buying_power = qty * ltp
        sl_pct       = (abs(ltp - sl_price)  / ltp) * 100
        tgt_pct      = (abs(tgt_price - ltp) / ltp) * 100

        print(f"  📌 [{symbol}] Signal: {signal} | LTP: ₹{ltp} | Qty: {qty}")
        print(f"     Buying power : ₹{buying_power:,.0f}")
        print(f"     SL           : ₹{sl_price}  ({sl_pct:.2f}%  = ₹{per_stock_loss:.0f} risk)")
        print(f"     Target       : ₹{tgt_price}  ({tgt_pct:.2f}% = ₹{per_stock_target:.0f} reward)")
        print(f"     Risk:Reward  : 1:{per_stock_target/per_stock_loss:.1f}")

        # Place MARKET order (entry only — we manage SL/TP via WebSocket)
        order_id = broker.place_market_order(security_id, signal, qty)

        if not order_id:
            print(f"  ❌ [{symbol}] Entry order failed.\n")
            continue

        # Telegram entry notification
        telegram_notify.notify_entry(
            symbol       = symbol,
            signal       = signal,
            entry_price  = ltp,
            qty          = qty,
            sl           = sl_price,
            target       = tgt_price,
        )

        # Add to active positions with estimated entry price
        # Will be updated to actual fill price below
        position = {
            "symbol"       : symbol,
            "security_id"  : security_id,
            "order_id"     : order_id,
            "signal"       : signal,
            "entry_price"  : ltp,       # estimate — updated after fill confirmed
            "quantity"     : qty,
            "sl_price"     : sl_price,
            "target_price" : tgt_price,
            "last_ltp"     : ltp,
            "pnl"          : 0.0,
            "status"       : "FILLED",
        }
        active_positions.append(position)
        print()

    if not active_positions:
        print("  ⚠️  No positions entered.")
        return

    print(f"  ✅ {len(active_positions)} position(s) entered.")
    print(f"  🔄 Fetching actual fill prices...\n")

    # 2-second pause before fetching fills: Dhan's order-status API can
    # briefly return "PENDING" even after a MARKET fills in practice.
    # Without this sleep, get_order_fill_price often reads a stale status
    # and falls back to the LTP estimate.
    time.sleep(2)

    # Monitor is created BEFORE update_position_entry so we have a single
    # object holding all positions. monitor.start() is called LATER (in
    # run_monitor) — so no ticks flow until all fills are confirmed and
    # SL/TP recalculated. This ordering avoids a race where a tick could
    # trigger SL based on the stale (pre-fill) SL price.
    monitor = TickMonitor(active_positions)

    for p in active_positions:
        fill_price = broker.get_order_fill_price(p["order_id"], ltp_fallback=p["entry_price"])
        if fill_price:
            monitor.update_position_entry(p["security_id"], fill_price)
        else:
            print(f"  ⚠️  [{p['symbol']}] Could not confirm fill — using LTP estimate ₹{p['entry_price']}")

    return monitor


# ─── MONITOR PHASE ────────────────────────────────────────────────────────────

def run_monitor(monitor: TickMonitor):
    print(f"\n{'═'*64}")
    print(f"  MONITOR PHASE  [{_now_str()}]")
    print(f"  WebSocket live tick monitoring — SL/TP managed by us")
    print(f"{'═'*64}\n")

    # Start WebSocket monitor in background
    monitor.start()

    exit_time = _parse_time(config.MARKET_EXIT_TIME)

    # Main thread watches for 15:15 force exit
    while not monitor._done_event.is_set():
        if _current_time() >= exit_time:
            print(f"\n  ⏰ [{_now_str()}] {config.MARKET_EXIT_TIME} reached — force exiting all.")
            monitor.force_exit_all()
            break
        time.sleep(5)

    # Wait for monitor to fully finish
    monitor.wait()
    print(f"\n  ✅ [{_now_str()}] Algo complete.\n")


# ─── MAIN ─────────────────────────────────────────────────────────────────────

def _run_single_phase(phase_label: str):
    """
    Runs one complete phase: wait_for_start → run_entries → run_monitor.

    Assumes config.ALGO_START_TIME / MAX_ENTRY_TIME / PAPER_TRADING are
    already set to the right values for THIS phase (phase 2 callers monkey-
    patch these before calling this helper, then restore them after).
    """
    print(f"\n{'█'*64}")
    print(f"  ◆ {phase_label}")
    print(f"  Entry window : {config.ALGO_START_TIME} → {config.MAX_ENTRY_TIME}")
    print(f"  Mode         : {'📋 PAPER' if config.PAPER_TRADING else '🚀 LIVE'}")
    print(f"{'█'*64}")

    # Reset the module-level position tracker before each phase.
    # force_exit_all() doesn't remove positions from the list (only sets
    # their status to CLOSED), so phase 1 leftovers can linger. Clearing
    # here guarantees phase 2 starts from a clean slate.
    active_positions.clear()

    wait_for_start()
    monitor = run_entries()

    if not active_positions:
        print(f"  ℹ️  [{phase_label}] No positions entered. Skipping monitor.\n")
        return

    run_monitor(monitor)


def main():
    print("\n" + "═"*64)
    mode_tag = "  📋 [PAPER TRADING MODE — NO REAL ORDERS]" if config.PAPER_TRADING else "  🚀  LIVE TRADING MODE"
    print(f"  DHAN INTRADAY ALGO  —  MARKET ORDER + WEBSOCKET MODE")
    print(mode_tag)
    print("═"*64)
    print(f"  Capital         : ₹{config.DEPLOYED_CAPITAL:,}")
    print(f"  Leverage        : {config.LEVERAGE}x")
    print(f"  Buying power    : ₹{config.DEPLOYED_CAPITAL * config.LEVERAGE:,}")

    mode = config.SCREENER_MODE.upper()
    if mode == "GAINERS":
        stocks_label = f"{config.NUM_GAINERS} gainer(s) — LONG trades"
    elif mode == "LOSERS":
        stocks_label = f"{config.NUM_LOSERS} loser(s) — SHORT trades"
    else:
        stocks_label = f"{config.NUM_GAINERS} gainer(s) + {config.NUM_LOSERS} loser(s)"

    print(f"  Stocks          : {stocks_label}")
    print(f"  Daily Loss Limit: ₹{config.DAILY_LOSS_LIMIT:,}")
    print(f"  Daily Target    : ₹{config.DAILY_TARGET:,}")
    print(f"  Phase 1 window  : {config.ALGO_START_TIME} → {config.MAX_ENTRY_TIME}")
    if config.SECOND_PHASE_ENABLED:
        p2_mode = "PAPER" if config.SECOND_PHASE_PAPER_TRADING else "LIVE"
        print(f"  Phase 2 window  : {config.SECOND_PHASE_START_TIME} → {config.SECOND_PHASE_MAX_ENTRY_TIME}  ({p2_mode}) — runs after phase 1, regardless of P&L")
    else:
        print(f"  Phase 2         : DISABLED")
    print(f"  Force exit at   : {config.MARKET_EXIT_TIME}")
    print(f"  Order type      : MARKET (SL/TP via WebSocket — we control it)")
    print("═"*64 + "\n")

    # ── PHASE 1 ───────────────────────────────────────────────────────────
    _run_single_phase("PHASE 1 (morning)")

    # ── PHASE 2 DECISION ──────────────────────────────────────────────────
    # Phase 2 is now an ALWAYS-RUN second session — not a loss recovery.
    # The only reason to skip it is a timing collision: if phase 1 was
    # still holding a position past SECOND_PHASE_MAX_ENTRY_TIME, we let
    # phase 1 run to completion rather than starting a competing session.
    # Phase 1 P&L is shown for context but does NOT gate phase 2.
    phase1_pnl = trade_logger.today_gross_pnl()

    print(f"\n{'─'*64}")
    print(f"  PHASE 1 DONE  —  Net P&L today: ₹{phase1_pnl:+.2f}")
    print(f"{'─'*64}")

    if not config.SECOND_PHASE_ENABLED:
        print("  ℹ️  Phase 2 disabled in config.SECOND_PHASE_ENABLED.")
    elif _current_time() >= _parse_time(config.SECOND_PHASE_MAX_ENTRY_TIME):
        # Phase 1 ran past the phase 2 entry window — skip to avoid colliding
        # with phase 1 positions still being managed.
        print(f"  ⚠️  Phase 1 ran past phase 2 entry window "
              f"({config.SECOND_PHASE_MAX_ENTRY_TIME}) — skipping phase 2.")
    else:
        # Run phase 2 unconditionally. Monkey-patch config temporarily so
        # wait_for_start() and run_entries() (which read from config) use
        # phase 2 settings. The try/finally guarantees the original values
        # are restored even if phase 2 crashes, which matters for daily
        # summary code that reads them after.
        print(f"  🔁 Starting PHASE 2 (afternoon session).")

        orig_start = config.ALGO_START_TIME
        orig_max   = config.MAX_ENTRY_TIME
        orig_paper = config.PAPER_TRADING

        config.ALGO_START_TIME = config.SECOND_PHASE_START_TIME
        config.MAX_ENTRY_TIME  = config.SECOND_PHASE_MAX_ENTRY_TIME
        config.PAPER_TRADING   = config.SECOND_PHASE_PAPER_TRADING

        try:
            _run_single_phase("PHASE 2 (afternoon)")
        finally:
            config.ALGO_START_TIME = orig_start
            config.MAX_ENTRY_TIME  = orig_max
            config.PAPER_TRADING   = orig_paper

    # ── Daily Summary (covers trades from BOTH phases) ────────────────────
    try:
        import csv
        from datetime import datetime
        today = datetime.now().strftime("%d-%m-%Y")
        today_trades = []
        if __import__('os').path.exists("trades.csv"):
            with open("trades.csv", newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    if row.get("date") == today:
                        row["gross_pnl"] = float(row.get("gross_pnl", 0))
                        today_trades.append(row)
        telegram_notify.notify_daily_summary(today_trades)
    except Exception:
        pass


if __name__ == "__main__":
    main()