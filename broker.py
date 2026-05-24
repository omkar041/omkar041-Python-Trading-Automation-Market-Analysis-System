# ─────────────────────────────────────────────────────────────────────────────
#  broker.py  —  All Dhan order operations
#
#  NEW APPROACH: Plain MARKET order (no Super Order)
#  SL/TP is monitored by our own WebSocket tick feed in monitor.py
#  Exit is a plain reverse MARKET order placed by us when SL/TP is hit
# ─────────────────────────────────────────────────────────────────────────────

import time
import requests
import config
from login import dhan, HEADERS


# ─── QUANTITY CALCULATION ─────────────────────────────────────────────────────
#
# Capital is split equally across qualifying stocks. Each stock's slice is
# then multiplied by LEVERAGE (Dhan gives 5x for MIS/intraday on most stocks).
# Floor division ensures we never exceed buying power; max(..., 1) guarantees
# at least 1 share so a single signal never silently drops to zero qty.

def calculate_quantity(ltp: float, num_stocks: int) -> int:
    """
    buying_power = (DEPLOYED_CAPITAL / num_stocks) * LEVERAGE
    quantity     = floor(buying_power / ltp)
    """
    buying_power = (config.DEPLOYED_CAPITAL / num_stocks) * config.LEVERAGE
    return max(int(buying_power // ltp), 1)


# ─── SL / TARGET PRICE CALCULATION ───────────────────────────────────────────
#
# SL/target are expressed as RUPEE amounts (not percentages). This way the
# per-trade P&L is fixed and predictable regardless of the stock's price.
# Example: ₹1000 loss limit ÷ 500 qty = ₹2/share SL distance.
#
# A percentage-based SL would give wildly different absolute losses for a
# ₹100 stock vs a ₹1500 stock — bad for consistent risk sizing.

def calculate_sl_target(signal: str, entry_ltp: float, quantity: int,
                        per_stock_loss: float, per_stock_target: float) -> tuple[float, float]:
    """
    Your exact formula:
      buying_power  = qty * entry_ltp
      target_pct    = per_stock_target / buying_power   (e.g. 1500/125000 = 1.2%)
      sl_pct        = per_stock_loss   / buying_power   (e.g. 500/125000  = 0.4%)

      LONG:  target = entry + (per_stock_target / qty)
             sl     = entry - (per_stock_loss   / qty)
      SHORT: target = entry - (per_stock_target / qty)
             sl     = entry + (per_stock_loss   / qty)

    Returns: (sl_price, target_price)
    """
    sl_dist  = round(per_stock_loss   / quantity, 2)
    tgt_dist = round(per_stock_target / quantity, 2)

    if signal == "LONG":
        sl_price  = round(entry_ltp - sl_dist,  2)
        tgt_price = round(entry_ltp + tgt_dist, 2)
    else:
        sl_price  = round(entry_ltp + sl_dist,  2)
        tgt_price = round(entry_ltp - tgt_dist, 2)

    return sl_price, tgt_price


# ─── PLACE MARKET ENTRY ORDER ─────────────────────────────────────────────────

def place_market_order(security_id: str, signal: str, quantity: int) -> str | None:
    """
    Places a plain MARKET order for entry.
    Returns order_id on success, None on failure.
    In PAPER_TRADING mode: skips real order, returns a fake order_id.
    """
    direction = "📈 LONG  BUY" if signal == "LONG" else "📉 SHORT SELL"

    if config.PAPER_TRADING:
        fake_id = f"PAPER-{int(time.time())}"
        print(f"  📋 [PAPER] Simulated entry | {direction} | Qty: {quantity}")
        print(f"     OrderID: {fake_id}")
        return fake_id

    txn_type = dhan.BUY if signal == "LONG" else dhan.SELL

    try:
        response = dhan.place_order(
            security_id      = str(security_id),
            exchange_segment = dhan.NSE,
            transaction_type = txn_type,
            quantity         = quantity,
            order_type       = dhan.MARKET,
            product_type     = dhan.INTRA,
            price            = 0,
        )

        if response.get("status") == "success":
            order_id = response["data"]["orderId"]
            print(f"  ✅ Market Order placed | {direction} | Qty: {quantity}")
            print(f"     OrderID: {order_id}")
            return order_id
        else:
            print(f"  ❌ Market Order failed: {response}")
            return None

    except Exception as e:
        print(f"  ❌ Market Order exception: {e}")
        return None


# ─── GET ACTUAL FILL PRICE FROM ORDER ────────────────────────────────────────

def get_order_fill_price(order_id: str, ltp_fallback: float = None) -> float | None:
    """
    Polls Dhan order list to get the averageTradedPrice after MARKET fill.
    In PAPER_TRADING mode: returns ltp_fallback as the simulated fill price.
    """
    # MARKET orders don't fill at the LTP we saw when placing — there's always
    # some slippage. We poll up to 5× with a 1s gap because Dhan's order API
    # can lag a second or two behind the actual fill. Using the real fill
    # price is critical: SL/TP are recalculated from it, so a stale LTP would
    # give a wrong SL distance and either over-risk or under-target.
    if config.PAPER_TRADING:
        # Simulate fill at current LTP (passed in from main.py)
        if ltp_fallback:
            print(f"  📋 [PAPER] Simulated fill @ ₹{ltp_fallback}")
            return ltp_fallback
        return None

    for attempt in range(5):
        try:
            time.sleep(1)
            r = requests.get(
                "https://api.dhan.co/v2/orders",
                headers=HEADERS,
                timeout=10
            )
            if r.status_code != 200:
                continue
            for order in r.json():
                if str(order.get("orderId")) == str(order_id):
                    status    = order.get("orderStatus", "")
                    avg_price = order.get("averageTradedPrice", 0)
                    if status == "TRADED" and avg_price > 0:
                        return float(avg_price)
        except Exception as e:
            print(f"  ⚠️  Fill price fetch error (attempt {attempt+1}): {e}")

    return None


# ─── PLACE EXIT ORDER ─────────────────────────────────────────────────────────

def place_exit_order(security_id: str, signal: str, quantity: int, reason: str) -> bool:
    """
    Places a reverse MARKET order to exit the position.
    Called by monitor when SL or TP is hit, or at 15:15.
    In PAPER_TRADING mode: skips real order, prints simulated exit.
    """
    if config.PAPER_TRADING:
        print(f"  📋 [PAPER] Simulated exit [{reason}] | Qty: {quantity}")
        return True

    exit_txn = dhan.SELL if signal == "LONG" else dhan.BUY

    try:
        response = dhan.place_order(
            security_id      = str(security_id),
            exchange_segment = dhan.NSE,
            transaction_type = exit_txn,
            quantity         = quantity,
            order_type       = dhan.MARKET,
            product_type     = dhan.INTRA,
            price            = 0,
        )
        if response.get("status") == "success":
            print(f"  ✅ Exit placed [{reason}] | OrderID: {response['data']['orderId']}")
            return True
        else:
            print(f"  ❌ Exit order failed [{reason}]: {response}")
            return False
    except Exception as e:
        print(f"  ❌ Exit order exception [{reason}]: {e}")
        return False


# ─── GET LIVE LTP (REST fallback) ────────────────────────────────────────────

def get_ltp(security_id: str) -> float | None:
    time.sleep(1)
    try:
        r = requests.post(
            "https://api.dhan.co/v2/marketfeed/ltp",
            json={"NSE_EQ": [int(security_id)]},
            headers=HEADERS,
            timeout=5
        )
        if r.status_code != 200:
            return None
        return float(r.json()["data"]["NSE_EQ"][str(security_id)]["last_price"])
    except Exception:
        return None


def get_ltp_batch(security_ids: list[str]) -> dict:
    time.sleep(1)
    try:
        r = requests.post(
            "https://api.dhan.co/v2/marketfeed/ltp",
            json={"NSE_EQ": [int(sid) for sid in security_ids]},
            headers=HEADERS,
            timeout=5
        )
        if r.status_code != 200:
            return {}
        raw = r.json().get("data", {}).get("NSE_EQ", {})
        return {str(k): float(v["last_price"]) for k, v in raw.items()}
    except Exception:
        return {}