[README.txt](https://github.com/user-attachments/files/28192009/README.txt)
================================================================
   DHAN VOLATILITY INTRADAY ALGO — STUDENT EDITION
================================================================

What this is:
A fully automated intraday trading algo for Dhan that picks the
top 1 gainer + 1 loser from NSE every morning, checks 2 momentum
indicators on 1-min candles, and trades them MARKET with custom
SL/TP managed via WebSocket live ticks.

It runs two independent sessions per day (10:30 morning + 2:30
afternoon), supports trailing stop-loss, paper trading, Telegram
notifications, daily log files, and a visual HTML dashboard.

----------------------------------------------------------------
  TABLE OF CONTENTS
----------------------------------------------------------------
  1. SAFETY FIRST — read before doing anything
  2. WHAT YOU NEED (accounts, software, money)
  3. INSTALLATION (Python + libraries)
  4. CREDENTIALS SETUP (Dhan + Telegram)
  5. CONFIGURATION (every setting explained)
  6. HOW TO RUN (paper mode → live)
  7. THE STRATEGY (how the algo decides what to trade)
  8. THE TWO PHASES (morning + afternoon)
  9. TRAILING STOP-LOSS (what it does, when to use)
 10. FILES IN THIS BUNDLE (purpose of each one)
 11. THE TRADES.CSV LOG
 12. THE HTML DASHBOARD
 13. DAILY LOG FILES (logs/ folder)
 14. COMMON ISSUES & FIXES
 15. CHANGING THE STRATEGY
 16. DISCLAIMER

================================================================
  1. SAFETY FIRST
================================================================

* This algo trades REAL money when PAPER_TRADING = False in
  config.py. You can lose money. Markets can gap. Bugs exist.

* DEFAULT IS PAPER MODE. The bundle ships with PAPER_TRADING = True.
  Run it that way for AT LEAST 1-2 weeks of trading days before
  even thinking about going live.

* Past performance != future performance. The strategy may stop
  working at any time due to market regime changes.

* You are responsible for your own losses. The author of this
  code makes no guarantees of profitability.

* Start with the smallest capital you can in DEPLOYED_CAPITAL
  (e.g. 25,000) when you first go live. Scale up only after
  consistent wins.

================================================================
  2. WHAT YOU NEED
================================================================

  * A funded Dhan account with API access enabled
  * Windows PC or VPS that's on at trading hours (9:00 AM - 3:30 PM IST)
  * Stable internet (1 Mbps+ is fine)
  * Python 3.11 or newer
  * (Optional) A Telegram account if you want trade notifications

================================================================
  3. INSTALLATION
================================================================

  Step A: Install Python 3.11+
    Download from python.org. During install, CHECK
    "Add Python to PATH".

  Step B: Open PowerShell or Command Prompt and install
          the required libraries:

      pip install requests pandas numpy pyotp websocket-client dhanhq

  That's it. No virtualenv needed for a single-purpose script
  like this — but feel free to use one if you prefer.

================================================================
  4. CREDENTIALS SETUP
================================================================

  You need to add YOUR OWN credentials in 3 places. All the
  files marked with "XXX" placeholders need to be edited.

  ──── 4.1  DHAN CREDENTIALS ──────────────────────────────────

  File: auto_login.py  (lines marked with "👈 add your own")

      DHAN_CLIENT_ID = "XXX"      # 👈 add your own
      DHAN_PIN       = "XXX"      # 👈 add your own
      TOTP_SECRET    = "XXX"      # 👈 add your own

  How to get each one:

  CLIENT ID:
    Open Dhan app → Profile (top-left) → "Client ID" is
    a 10-digit number (e.g. 0000000000).

  PIN:
    Your normal 6-digit Dhan login PIN.

  TOTP_SECRET:
    Dhan app → Settings → "DhanHQ Trading APIs" → "Generate
    Access Token". A QR code appears.
    - Scan the QR with Google Authenticator (or any TOTP app)
      so you can also get codes manually if needed.
    - Tap "Show secret key" — you'll see a 32-character code
      (e.g. AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA — 32 random A-Z + 2-7 chars).
    - Copy that string into TOTP_SECRET.
    - This secret is shown ONCE. Save it somewhere safe.

  Also paste your CLIENT_ID into config.py:

      CLIENT_ID = "XXX"      # 👈 add your own

  ──── 4.2  TELEGRAM (OPTIONAL) ───────────────────────────────

  File: telegram_notify.py

      BOT_TOKEN = "XXX"      # 👈 add your own
      CHAT_ID   = "XXX"      # 👈 add your own

  How to get them:

  BOT_TOKEN:
    Telegram → search "@BotFather" → /newbot → follow prompts.
    BotFather will reply with a token like
    "0000000000:AAAaaa-AAaaaaAAAAaaaa-AAaaaAaaaaa".

  CHAT_ID:
    Send any message to your new bot first.
    Then open this URL in browser (replace BOT_TOKEN):
        https://api.telegram.org/bot<BOT_TOKEN>/getUpdates
    You'll see JSON with "chat":{"id":1234567890,...}.
    That number is your CHAT_ID.

  If you skip Telegram, just leave both as "XXX". The algo
  will run fine without notifications.

================================================================
  5. CONFIGURATION (every setting in config.py)
================================================================

  PAPER_TRADING (True/False)
    True  = simulates trades, never sends real orders.
    False = LIVE. Real money. Real losses.
    *** START WITH TRUE ***

  DEPLOYED_CAPITAL
    Your trading capital in INR (e.g. 50000 = ₹50,000).
    Quantity of shares to buy is calculated from this.

  LEVERAGE
    Dhan gives 5x intraday leverage on most stocks. Don't
    change unless you know what you're doing.

  ──── Stock Selection ────────────────────────────────────────

  SCREENER_MODE
    "BOTH"    = pick gainers AND losers (default)
    "GAINERS" = only LONG trades on top gainers
    "LOSERS"  = only SHORT trades on top losers

  NUM_GAINERS / NUM_LOSERS
    How many top movers to pick from each side. Default 1+1
    means up to 2 stocks per session.

  MIN_PCT_CHANGE / MAX_PCT_CHANGE
    Stock must have moved at least MIN_PCT_CHANGE %
    (default 3%) but not more than MAX_PCT_CHANGE %
    (default 10%). Below 3% = weak gap. Above 10% =
    likely exhausted, reversal risk.

  MIN_LTP / MAX_LTP
    Price band. Below ₹100 = thin, wide spreads.
    Above ₹1500 = quantity becomes too small.

  MIN_LEVERAGE_REQUIRED
    Stock must offer this much intraday leverage at Dhan.
    Default 5.0 (5x). Stocks with less are filtered out.

  MIN_VOLUME
    Minimum daily traded volume in shares. Default 200,000.
    Below this = SL can gap through, slippage hurts.

  ──── Risk Management ────────────────────────────────────────

  Two distinct risk regimes based on how many stocks are
  actually traded:

  When 2 stocks trade together (DAILY limits split 50/50):
    DAILY_LOSS_LIMIT = 4000   → each stock gets ₹2000 risk
    DAILY_TARGET     = 6000   → each stock gets ₹3000 target

  When only 1 stock trades:
    SINGLE_STOCK_LOSS_LIMIT = 2000   → ₹2000 SL
    SINGLE_STOCK_TARGET     = 3000   → ₹3000 target

  These are RUPEE amounts, not percentages. The algo converts
  to a price-distance using qty = (capital × leverage) / LTP.

  ──── Trailing Stop Loss ─────────────────────────────────────

  TRAILING_ENABLED (True/False)
    True  = when target is hit, don't exit. Move SL up to
            old target and set new target ₹TRAILING_AMOUNT
            further. Repeats until price reverses.
    False = exit immediately at first target.

  TRAILING_AMOUNT
    Step size in rupees (default 500). Example with
    initial target = ₹3000, TRAILING_AMOUNT = 500:
      ₹3000 hit → SL → ₹3000, target → ₹3500
      ₹3500 hit → SL → ₹3500, target → ₹4000
      ₹4000 hit → SL → ₹4000, target → ₹4500
      ₹4499 (reversal) → exit at LTP, book ~₹4500 profit

  ──── Timing ─────────────────────────────────────────────────

  PHASE 1 (morning):
    ALGO_START_TIME  = "10:30"   # earliest entry
    MAX_ENTRY_TIME   = "10:35"   # last entry allowed

  PHASE 2 (afternoon):
    SECOND_PHASE_ENABLED        = True   # turn off if you only want phase 1
    SECOND_PHASE_START_TIME     = "14:30"
    SECOND_PHASE_MAX_ENTRY_TIME = "14:35"
    SECOND_PHASE_PAPER_TRADING  = True   # paper-only for phase 2 by default

  Force exit:
    MARKET_EXIT_TIME = "15:14"   # close all open positions before bell

  ──── Strategy / Indicators ──────────────────────────────────

  CANDLE_TIMEFRAME = 1     # use 1-minute candles
  NUM_CANDLES      = 100   # how many candles to fetch (warm-up)

  Volume-Weighted Trend:
    VWT_VWMA_LENGTH    = 34
    VWT_ATR_MULTIPLIER = 1.5

  Supertrend:
    ST_ATR_PERIOD = 10
    ST_FACTOR     = 3.0

  Don't change these unless you've back-tested the new values.

================================================================
  6. HOW TO RUN
================================================================

  ──── 6.1  SET PAPER MODE (do this first) ────────────────────

  In config.py, ensure:
      PAPER_TRADING              = True
      SECOND_PHASE_PAPER_TRADING = True

  ──── 6.2  RUN THE SCHEDULER ─────────────────────────────────

  Open PowerShell in the algo folder, then:

      python scheduler.py

  What happens:
    - Generates a fresh Dhan token (you'll see a TOTP request)
    - Sleeps until ALGO_START_TIME (10:30 by default)
    - Runs phase 1: screens stocks, places (paper) entries,
      monitors live ticks, exits at SL/TP/15:14
    - Sleeps until SECOND_PHASE_START_TIME (14:30 by default)
    - Runs phase 2 same way
    - At market close, sleeps until next trading day

  Leave it running. It handles weekends and NSE holidays
  automatically. Press Ctrl+C to stop.

  ──── 6.3  RUN MAIN.PY DIRECTLY (one-shot test) ──────────────

  If you just want to test once without scheduling:

      python main.py

  Same logic, but exits after the day's run instead of
  looping forever.

  ──── 6.4  GOING LIVE ────────────────────────────────────────

  After 1-2 weeks of consistent paper performance:

  1. Set PAPER_TRADING = False in config.py
  2. Optionally keep SECOND_PHASE_PAPER_TRADING = True
     for one more week (only phase 1 goes live, phase 2
     stays paper). This is a smart safety ramp.
  3. Run the algo. Watch the first few trades closely.

================================================================
  7. THE STRATEGY
================================================================

  The algo only enters when BOTH momentum indicators agree:

  Indicator 1 — Volume Weighted Trend (VWT):
    A custom band indicator. Builds a Volume-Weighted Moving
    Average (VWMA) over the last 34 candles, then puts ATR
    bands around it. When price breaks above the upper band,
    trend = bullish. Below the lower band, trend = bearish.
    Stays in the same state between bands.

  Indicator 2 — Supertrend:
    Standard TradingView ta.supertrend with ATR period 10
    and multiplier 3.0. Uses RMA for ATR (Wilder smoothing),
    matches Pine Script exactly.

  Entry:
    LONG  = both indicators bullish (VWT = +1 AND ST = +1)
    SHORT = both indicators bearish (VWT = -1 AND ST = -1)
    Otherwise: NO SIGNAL, no trade.

  Exit:
    - SL hit       → MARKET exit, log loss
    - Target hit   → MARKET exit if TRAILING_ENABLED = False
                     Or move SL up + new target if = True
    - 15:14        → MARKET exit any remaining open positions

================================================================
  8. THE TWO PHASES
================================================================

  PHASE 1 (morning, 10:30 default):
    - Runs the screener
    - Picks up to NUM_GAINERS + NUM_LOSERS stocks
    - Checks signals on each
    - Trades the ones with valid signals
    - Monitors via WebSocket until SL/TP/15:14

  PHASE 2 (afternoon, 14:30 default):
    - Same logic, but runs in the afternoon
    - Runs ALWAYS when SECOND_PHASE_ENABLED = True
      (regardless of phase 1 P&L — profit or loss)
    - Only skipped if a phase 1 trade is still holding past
      SECOND_PHASE_MAX_ENTRY_TIME (rare — usually phase 1
      closes well before 14:30)
    - Has its own PAPER_TRADING flag so you can run phase 1
      live and phase 2 paper, or vice versa.

================================================================
  9. TRAILING STOP-LOSS
================================================================

  Default: TRAILING_ENABLED = False

  Purpose: lock in profit when a trade keeps moving in your
  favor past the original target.

  How it works (LONG example, target ₹3000, TRAILING_AMOUNT 500):
    Tick 1: P&L = +₹2950 → still below target, just monitor
    Tick 2: P&L = +₹3001 → TARGET HIT
              → IF trailing OFF: exit now, +₹3000 profit
              → IF trailing ON:  SL moves up to +₹3000 P&L
                                  level, new target = +₹3500
    Tick 3: P&L = +₹3501 → second target hit
              → SL moves to +₹3500, new target = +₹4000
    Tick 4: P&L = +₹3499 → triggers the SL we just locked
              → MARKET exit, book +₹3500

  Trade-off:
    - Trailing helps on big runners (capture more)
    - Trailing hurts on choppy targets (gets stopped at +₹3000
      instead of cleanly exiting at +₹3000)

  Recommendation: paper-test both modes for 2 weeks each
  and pick the one with better total P&L.

================================================================
 10. FILES IN THIS BUNDLE
================================================================

  scheduler.py         Main entry point. Run this once and
                       leave it running. Handles daily wake-up,
                       weekends, holidays, and runs main.py
                       as subprocess each trading day.

  main.py              The algo orchestrator. Runs phase 1,
                       optionally phase 2, then exits.

  config.py            ALL settings live here. Edit this when
                       you want to change behaviour. Add your
                       CLIENT_ID here.

  auto_login.py        Generates a fresh Dhan access token
                       every morning using TOTP. Add your
                       CLIENT_ID, PIN, TOTP_SECRET here.

  login.py             Stamps the token into HTTP headers and
                       initialises Dhan SDK. Imported by other
                       modules.

  screener.py          Fetches NSE top gainers/losers, applies
                       filters, returns trade candidates.

  strategy.py          Computes the two indicators (VWT and
                       Supertrend) and returns LONG/SHORT/NO
                       SIGNAL for a given stock.

  broker.py            Talks to Dhan API: place market order,
                       fetch LTP, fetch fill price, place
                       exit order. Has paper-mode shortcuts.

  monitor.py           WebSocket live-tick monitor. Watches
                       every position, checks SL/TP on every
                       tick, handles trailing logic, force-exits
                       at 15:14.

  trade_logger.py      Appends every closed trade to trades.csv.
                       Has retry-on-lock logic + fallback file
                       for the "Excel-has-it-open" case.
                       Also auto-merges any pending fallback
                       files at startup.

  telegram_notify.py   Sends entry/exit/daily-summary messages
                       to your Telegram. Add BOT_TOKEN and
                       CHAT_ID here. Optional — leave as XXX
                       to skip.

  logger_setup.py      Mirrors all stdout/stderr to a daily
                       log file (logs/YYYY-MM-DD.log). So if
                       you accidentally close the terminal,
                       you can still review what happened.

  generate_dashboard.py
                       Reads trades.csv, builds dashboard.html
                       with charts, KPIs, and trade table.
                       Run it whenever you want fresh stats:
                           python generate_dashboard.py

  README.txt           This file you're reading.

================================================================
 11. THE TRADES.CSV LOG
================================================================

  Every closed trade gets one row in trades.csv with 13 columns:

    date            DD-MM-YYYY (e.g. 30-04-2026)
    day             Weekday name (Monday, Tuesday, ...)
    entry_time      HH:MM:SS when we entered
    exit_time       HH:MM:SS when we exited
    symbol          NSE trading symbol (e.g. HAVELLS)
    signal          LONG or SHORT
    entry_price     Actual fill price (₹)
    exit_price      Last seen LTP at exit (₹)
    quantity        Number of shares
    buying_power    entry_price × quantity (₹)
    gross_pnl       Realized P&L in ₹ (negative = loss)
    max_profit_reached
                    Highest unrealized P&L during the trade.
                    On a loss this shows "how much we were UP
                    before reversing". On a winner this is ≈
                    gross_pnl.
    exit_reason     SL HIT, TARGET HIT, TRAIL EXIT (Nx bumps),
                    or 15:15 TIME EXIT.

  IMPORTANT: don't keep trades.csv open in Excel during
  trading hours. Excel takes an exclusive lock and the algo
  can't write to it. The algo handles this with retries and
  a fallback file (trades_pending_*.csv), and auto-merges
  those at next startup, but it's cleaner to just close
  Excel before trading.

================================================================
 12. THE HTML DASHBOARD
================================================================

  After at least one closed trade exists in trades.csv, run:

      python generate_dashboard.py

  It writes dashboard.html. Double-click it to open in any
  browser. You'll see:

    - Net P&L card with green/red color
    - Win rate, avg win, avg loss
    - Best & worst trades
    - "Profit Left on Table" (sum of how much you gave back
      from peak unrealized to realized — useful for evaluating
      if trailing or a different target would help)
    - Cumulative P&L line chart
    - Daily P&L bar chart
    - Win/Loss donut
    - P&L by Day of Week (great for spotting Friday-loses
      patterns or similar)
    - P&L by Direction (LONG vs SHORT)
    - Exit reasons donut
    - Full trade table (newest first)

  Re-run the script anytime to refresh.
  No backend needed — it's a single static HTML file.

================================================================
 13. DAILY LOG FILES
================================================================

  Every day's terminal output is automatically saved to
  logs/YYYY-MM-DD.log (the logs/ folder is created on first
  run). Both scheduler.py and main.py append to the same daily
  file so you get one chronological log per trading day.

  Useful for:
    - Reviewing tick-by-tick price action when a trade went
      wrong ("when did SL really get triggered?")
    - Recovering trade data if trades.csv was locked
    - Debugging crashes — last few lines tell you where it died

  Old log files don't auto-delete. Once you have months of
  data, you can manually clean out the logs/ folder.

================================================================
 14. COMMON ISSUES & FIXES
================================================================

  ──── ISSUE: "trades.csv IS LOCKED" warning at startup ──────

  CAUSE: You have trades.csv open in Excel (or another app
  has an exclusive lock).
  FIX: Close the file. Restart the algo if it already started.

  The algo will run anyway — trades go to trades_pending_*.csv
  and auto-merge on next startup — but cleaner to just close
  Excel.

  ──── ISSUE: "Token generation timed out" ───────────────────

  CAUSE: Dhan auth server slow or your internet hiccup.
  FIX: The algo now retries 5 times with 30s timeouts.
  Just wait. If still failing after a couple of minutes,
  check internet and try again.

  ──── ISSUE: "No stocks qualified" — algo does nothing ─────

  CAUSE: All top movers got rejected by your filters.
  FIX: Check config.py filters. Maybe loosen MIN_PCT_CHANGE
  or MIN_VOLUME. Or check NSE has actually opened (algo
  will return nothing on holidays).

  ──── ISSUE: Algo took 3+ hours to close a trade ────────────

  This is normal sometimes. The strategy uses 1-min candles
  but the trade can drift sideways for hours before SL/TP
  hits. As long as exit happens (SL, target, trail, or
  15:14), it's working as designed.

  ──── ISSUE: Telegram notifications not arriving ───────────

  CAUSE 1: BOT_TOKEN or CHAT_ID still "XXX". FIX: Add real
  values.
  CAUSE 2: You haven't messaged your bot first. FIX: Open
  Telegram, find your bot, send anything.
  CAUSE 3: No internet. FIX: Check connectivity.

  ──── ISSUE: max_profit_reached column is empty ─────────────

  CAUSE: The trade was force-exited at 15:14 before any
  WebSocket tick arrived (very rare). FIX: None needed —
  the column will fall back to gross_pnl in this case.

================================================================
 15. CHANGING THE STRATEGY
================================================================

  The strategy is intentionally isolated to a single file:
  strategy.py.

  To use a different signal, edit ONE function:

      def get_signal(security_id) -> tuple[str, float | None]:
          # returns ("LONG"|"SHORT"|"NO SIGNAL", entry_ltp_or_None)

  Anything that returns LONG/SHORT/NO SIGNAL plus a float
  entry price will plug right in. The rest of the algo
  doesn't care HOW you decided.

  Example replacements:
    - Single indicator (just supertrend)
    - RSI-based mean reversion
    - Opening range breakout
    - News sentiment from an external API
    - ML model output

  Don't break the function signature and you can swap
  strategies in a few lines.

================================================================
 16. DISCLAIMER
================================================================

  This software is provided "as is" without warranty of any
  kind. Trading carries significant financial risk. The
  authors and distributors of this code are not responsible
  for any losses incurred by its use.

  Before going live:
    - Read every config option you can edit.
    - Paper-trade for at least 2 weeks.
    - Start with the smallest capital you can.
    - Watch the first 10+ live trades manually.
    - Have a kill switch ready (Ctrl+C in the terminal).

  Markets are not solved problems. Be humble. Be small.
  Survive long enough to learn.

================================================================
  Happy trading. May your fills be tight and your SLs untouched.
================================================================
