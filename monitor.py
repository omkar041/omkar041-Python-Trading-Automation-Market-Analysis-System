# ─────────────────────────────────────────────────────────────────────────────
#  monitor.py  —  WebSocket tick-by-tick SL/TP monitor
#
#  Connects to Dhan's live feed WebSocket.
#  Subscribes to all active position securities.
#  On every tick: checks if SL or TP is hit → places exit order immediately.
#
#  This replaces the old Super Order approach.
#  We control SL/TP ourselves — which means we can add trailing SL later.
# ─────────────────────────────────────────────────────────────────────────────

import struct
import json
import threading
import time
import ssl
import websocket
from datetime import datetime

import config
import broker
import trade_logger
import telegram_notify

# ── WebSocket request/response codes (from Dhan docs) ────────────────────────
REQUEST_TICKER  = 15    # Subscribe: LTP only (lightest, fastest)
RESP_TICKER     = 2
RESP_PREV_CLOSE = 6
RESP_DISCONNECT = 50

# ── Exchange segment code for NSE_EQ ─────────────────────────────────────────
NSE_EQ_CODE = "NSE_EQ"


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


# ─────────────────────────────────────────────────────────────────────────────
#  TickMonitor class
#  One instance per algo run. Holds all active positions and a single WS conn.
# ─────────────────────────────────────────────────────────────────────────────

class TickMonitor:
    """
    Monitors active positions via Dhan WebSocket live feed.

    Usage:
        monitor = TickMonitor(positions, on_all_closed_callback)
        monitor.start()          # non-blocking, runs in background thread
        monitor.wait()           # blocks until all positions close

    THREADING MODEL:
      - Main thread: creates monitor, waits on _done_event, fires 15:15 exit.
      - WS thread (_run_ws): receives ticks, calls _check_sl_tp under _lock.
      - Exit threads (_do_exit): one spawned per exit so the WS handler
        isn't blocked on a ~1s network call.
      - _lock guards: self.positions list + the _exited set.
      - _exited is checked inside the lock BEFORE placing any exit order,
        which is the single defense against double-exiting a position when
        two ticks arrive in quick succession above target.
    """

    def __init__(self, positions: list[dict], on_all_closed=None):
        """
        positions: list of position dicts from main.py
          Each must have:
            symbol, security_id, signal, entry_price,
            quantity, sl_price, target_price
        """
        self.positions      = positions          # shared list — modified in place
        self.on_all_closed  = on_all_closed      # optional callback
        self._ws            = None
        self._running       = True
        self._lock          = threading.Lock()
        self._done_event    = threading.Event()

        # Track which positions have already been exited (avoid double exit)
        self._exited = set()

    # ── Public API ────────────────────────────────────────────────────────────

    def start(self):
        """Start WebSocket in a background thread. Non-blocking."""
        # Record entry time for all positions
        from datetime import datetime
        for p in self.positions:
            if "entry_time" not in p:
                p["entry_time"] = datetime.now().strftime("%H:%M:%S")
        t = threading.Thread(target=self._run_ws, daemon=True)
        t.start()

    def stop(self):
        """Stop the monitor cleanly."""
        self._running = False
        if self._ws:
            self._ws.close()
        self._done_event.set()

    def wait(self):
        """Block until all positions are closed or monitor is stopped."""
        self._done_event.wait()

    def update_position_entry(self, security_id: str, actual_fill_price: float):
        """Call this after getting actual fill price from order API."""
        with self._lock:
            for p in self.positions:
                if p["security_id"] == security_id:
                    p["entry_price"] = actual_fill_price
                    # Recalculate SL and target based on actual fill.
                    # Match the same per-stock limit logic used at entry in main.py:
                    # 1 stock  → SINGLE_STOCK_* limits (full capital, tighter risk)
                    # 2+ stocks → split DAILY_* limits evenly
                    num_stocks = len(self.positions)
                    if num_stocks == 1:
                        per_stock_loss   = config.SINGLE_STOCK_LOSS_LIMIT
                        per_stock_target = config.SINGLE_STOCK_TARGET
                    else:
                        per_stock_loss   = config.DAILY_LOSS_LIMIT / num_stocks
                        per_stock_target = config.DAILY_TARGET      / num_stocks
                    sl, tgt = broker.calculate_sl_target(
                        p["signal"], actual_fill_price,
                        p["quantity"], per_stock_loss, per_stock_target
                    )
                    p["sl_price"]     = sl
                    p["target_price"] = tgt
                    print(f"  🔄 [{p['symbol']}] Fill confirmed @ ₹{actual_fill_price}")
                    print(f"     SL: ₹{sl}  |  Target: ₹{tgt}")
                    break

    def force_exit_all(self, reason: str = "15:15 TIME EXIT"):
        """
        Called at 15:15 — exit every remaining open position.

        Routes each exit through the SAME pathway as SL/TP exits
        (_trigger_exit → _do_exit) so we get the same side effects:
          - broker.place_exit_order
          - trade_logger.log_trade   (CSV)
          - telegram_notify.notify_exit
          - position removed from self.positions
          - _done_event set when last position is removed

        BUG FIX: previously this method placed the exit order directly
        but never logged the trade or sent the notification, so any trade
        force-exited at 15:15 was missing from trades.csv.
        """
        with self._lock:
            # Snapshot which positions still need exiting. Once _trigger_exit
            # is called, the position is added to _exited and a background
            # _do_exit thread is spawned (which removes the position from
            # the list once it finishes the cleanup).
            to_exit = [
                p for p in self.positions
                if p["security_id"] not in self._exited
            ]
            for p in to_exit:
                # Use last seen LTP as exit price reference (same as SL/TP path).
                # If no tick was ever seen for this position (unlikely),
                # fall back to entry_price so log_trade still has a number.
                ltp = p.get("last_ltp", p.get("entry_price", 0))
                self._trigger_exit(p, ltp, reason)

        # If there was nothing to exit, stop the monitor manually —
        # otherwise the _do_exit threads will stop it when they finish.
        if not to_exit:
            self.stop()

    # ── Internal: WebSocket lifecycle ─────────────────────────────────────────

    def _run_ws(self):
        """Runs the WebSocket connection with auto-reconnect."""
        retry_delay = 3

        while self._running and self.positions:
            self._ws = websocket.WebSocketApp(
                config.WS_URL,
                on_open    = self._on_open,
                on_message = self._on_message,
                on_error   = self._on_error,
                on_close   = self._on_close,
            )
            try:
                # ssl_opt bypasses certificate verification on Windows VPS
                ssl_opt = {"cert_reqs": ssl.CERT_NONE}
                self._ws.run_forever(ping_interval=20, ping_timeout=10, sslopt=ssl_opt)
            except Exception as e:
                print(f"  ⚠️  WS exception: {e}")

            if self._running and self.positions:
                print(f"  🔄 [{_now()}] WS disconnected — reconnecting in {retry_delay}s...")
                time.sleep(retry_delay)

        self._done_event.set()

    def _on_open(self, ws):
        print(f"  📡 [{_now()}] WebSocket connected — subscribing to live ticks...")
        with self._lock:
            instruments = [
                {"ExchangeSegment": NSE_EQ_CODE, "SecurityId": p["security_id"]}
                for p in self.positions
            ]
        msg = {
            "RequestCode"     : REQUEST_TICKER,
            "InstrumentCount" : len(instruments),
            "InstrumentList"  : instruments,
        }
        ws.send(json.dumps(msg))
        print(f"  ✅ Subscribed to {len(instruments)} security(ies) for live ticks\n")

    def _on_message(self, ws, message):
        # Dhan's v2 live feed sends BINARY packets, not JSON. Layout:
        #   byte 0     = response code (2 = ticker, 6 = prev close, 50 = disconnect)
        #   bytes 1-3  = message length + exchange segment
        #   bytes 4-7  = security_id (int32, little-endian)
        #   bytes 8-11 = LTP (float32, little-endian)  [for ticker packets]
        # Any packet < 8 bytes is malformed / heartbeat — ignore it.
        if not isinstance(message, (bytes, bytearray)) or len(message) < 8:
            return

        feed_code   = message[0]
        security_id = str(struct.unpack_from("<i", message, 4)[0])

        if feed_code == RESP_TICKER:
            ltp = struct.unpack_from("<f", message, 8)[0]
            self._check_sl_tp(security_id, round(ltp, 2))

        elif feed_code == RESP_DISCONNECT:
            code = struct.unpack_from("<h", message, 8)[0] if len(message) >= 10 else -1
            print(f"  ⚠️  [{_now()}] WS server disconnect code: {code}")

    def _on_error(self, ws, error):
        print(f"  ⚠️  [{_now()}] WS error: {error}")

    def _on_close(self, ws, code, msg):
        print(f"  📴 [{_now()}] WS closed (code={code})")

    # ── Internal: SL/TP check on every tick ───────────────────────────────────

    def _check_sl_tp(self, security_id: str, ltp: float):
        """
        Called on every tick for the given security.
        Checks if SL or TP is hit and places exit order.
        Thread-safe.
        """
        with self._lock:
            # Find the matching position
            position = None
            for p in self.positions:
                if p["security_id"] == security_id:
                    position = p
                    break

            if position is None or security_id in self._exited:
                return

            # Update live LTP and PnL for display
            position["last_ltp"] = ltp
            entry  = position["entry_price"]
            qty    = position["quantity"]
            signal = position["signal"]

            if signal == "LONG":
                position["pnl"] = round((ltp - entry) * qty, 2)
            else:
                position["pnl"] = round((entry - ltp) * qty, 2)

            # Track the highest PnL this trade ever reached. Useful on losing
            # trades to see "how much we were up before it reversed" — e.g.
            # if a trade peaks at +₹1500 and then exits at -₹2000 SL, the
            # max_pnl column in trades.csv will show 1500. Tells us we had
            # room to book earlier if we'd used trailing SL or a tighter
            # target. For winners, this equals (or slightly exceeds) the
            # realized gross_pnl.
            prev_max = position.get("max_pnl", position["pnl"])
            if position["pnl"] > prev_max:
                position["max_pnl"] = position["pnl"]
            else:
                position["max_pnl"] = prev_max

            sl_price  = position["sl_price"]
            tgt_price = position["target_price"]
            symbol    = position["symbol"]

            # ── TRAILING LOGIC ────────────────────────────────────────────────
            # When TRAILING_ENABLED, hitting target does NOT exit. Instead we
            # bump SL up to the just-hit target (locking in that profit) and
            # push a NEW target TRAILING_AMOUNT rupees further. The same
            # tick-level checks below then handle the new SL/target as if
            # they were the originals — so the "SL hit" branch becomes the
            # trailing-exit booking the locked profit.
            #
            # Trailing uses RUPEE step size (config.TRAILING_AMOUNT), so we
            # convert to a price step via /qty before adjusting target_price.
            #
            # trail_count tracks how many bumps happened — used for exit
            # reason labelling ("TRAIL EXIT (3x)") and for distinguishing
            # a true SL hit from a trailing-SL hit.
            trail_count = position.get("trail_count", 0)

            if config.TRAILING_ENABLED:
                price_step = config.TRAILING_AMOUNT / qty   # rupees → price points

                if signal == "LONG" and ltp >= tgt_price:
                    # Lock in current target as new SL, push target further up.
                    position["sl_price"]     = round(tgt_price, 2)
                    position["target_price"] = round(tgt_price + price_step, 2)
                    position["trail_count"]  = trail_count + 1
                    print(
                        f"  🪜 [{_now()}] TRAIL #{trail_count + 1} [{symbol}] "
                        f"LTP ₹{ltp} hit ₹{tgt_price} | "
                        f"new SL: ₹{position['sl_price']} | "
                        f"new Target: ₹{position['target_price']}"
                    )
                    return

                if signal == "SHORT" and ltp <= tgt_price:
                    # Lock in current target as new SL (now upper bound),
                    # push target further down.
                    position["sl_price"]     = round(tgt_price, 2)
                    position["target_price"] = round(tgt_price - price_step, 2)
                    position["trail_count"]  = trail_count + 1
                    print(
                        f"  🪜 [{_now()}] TRAIL #{trail_count + 1} [{symbol}] "
                        f"LTP ₹{ltp} hit ₹{tgt_price} | "
                        f"new SL: ₹{position['sl_price']} | "
                        f"new Target: ₹{position['target_price']}"
                    )
                    return

            # ── Check LONG exits ──────────────────────────────────────────────
            if signal == "LONG":
                if ltp <= sl_price:
                    # If trail_count > 0, this is a trailing SL exit (booking
                    # locked-in profit), not a true SL hit. Different label
                    # so the trade log clearly distinguishes the two cases.
                    reason = f"🪜 TRAIL EXIT ({trail_count}x bumps)" if trail_count > 0 else "🛑 SL HIT"
                    self._trigger_exit(position, ltp, reason)
                    return
                if ltp >= tgt_price:
                    # TRAILING_ENABLED was False — exit at first target hit.
                    self._trigger_exit(position, ltp, "🎯 TARGET HIT")
                    return

            # ── Check SHORT exits ─────────────────────────────────────────────
            else:
                if ltp >= sl_price:
                    reason = f"🪜 TRAIL EXIT ({trail_count}x bumps)" if trail_count > 0 else "🛑 SL HIT"
                    self._trigger_exit(position, ltp, reason)
                    return
                if ltp <= tgt_price:
                    self._trigger_exit(position, ltp, "🎯 TARGET HIT")
                    return

            # ── Print live tick ───────────────────────────────────────────
            paper_tag = " [PAPER]" if config.PAPER_TRADING else ""
            pnl_str  = f"₹{position['pnl']:+.2f}"
            sl_dist  = round(abs(ltp - sl_price), 2)
            tgt_dist = round(abs(tgt_price - ltp), 2)
            print(
                f"  📊{paper_tag} [{_now()}] {symbol:<12} LTP: ₹{ltp:<8.2f} "
                f"PnL: {pnl_str:<10} "
                f"SL: ₹{sl_price} ({sl_dist} away)  "
                f"Tgt: ₹{tgt_price} ({tgt_dist} away)"
            )

    def _trigger_exit(self, position: dict, ltp: float, reason: str):
        """
        Places exit order and removes position from active list.
        Called inside the lock — must not re-acquire lock.
        """
        sid    = position["security_id"]
        symbol = position["symbol"]
        pnl    = position["pnl"]

        # Add to _exited BEFORE spawning the exit thread. This is the
        # critical race guard — the next tick will arrive in milliseconds
        # and must see this security as already-exited, otherwise we'd
        # place a second (reverse-reverse) order and flip the position.
        self._exited.add(sid)

        print(f"\n  {reason}  [{symbol}]  LTP: ₹{ltp}  |  Est. PnL ≈ ₹{pnl:+.2f}")

        # Place exit in a separate thread so we don't block the WS message handler
        threading.Thread(
            target=self._do_exit,
            args=(position, reason),
            daemon=True
        ).start()

    def _do_exit(self, position: dict, reason: str):
        """Places the actual exit order. Runs in its own thread."""
        success = broker.place_exit_order(
            position["security_id"],
            position["signal"],
            position["quantity"],
            reason
        )

        exit_price = position.get("last_ltp", position.get("entry_price", 0))

        # ── DEFENSIVE: log_trade and notify_exit are best-effort. ──────────
        # If they raise (e.g. trades.csv locked by Excel, Telegram offline),
        # we MUST still proceed to remove the position from self.positions
        # and signal _done_event — otherwise the monitor hangs forever, the
        # next phase never starts, and the algo can't shut down at 15:15.
        # The exit order has already been placed at Dhan, so the trade is
        # really closed; we just need to clean up our internal bookkeeping.
        try:
            trade_logger.log_trade(position, exit_price, reason)
        except Exception as e:
            # log_trade has its own retry + fallback logic, so reaching
            # here means something truly unexpected. Print and move on.
            print(f"  ⚠️  trade_logger.log_trade crashed for [{position.get('symbol')}]: {type(e).__name__}: {e}")

        try:
            telegram_notify.notify_exit(
                symbol      = position["symbol"],
                signal      = position["signal"],
                entry_price = position["entry_price"],
                exit_price  = exit_price,
                qty         = position["quantity"],
                pnl         = position["pnl"],
                reason      = reason,
            )
        except Exception as e:
            print(f"  ⚠️  telegram_notify.notify_exit crashed for [{position.get('symbol')}]: {type(e).__name__}: {e}")

        with self._lock:
            if position in self.positions:
                self.positions.remove(position)

            # If all positions closed → stop monitor
            if not self.positions:
                print(f"\n  ✅ [{_now()}] All positions closed.\n")
                self._running = False
                if self._ws:
                    self._ws.close()
                self._done_event.set()

                if self.on_all_closed:
                    self.on_all_closed()