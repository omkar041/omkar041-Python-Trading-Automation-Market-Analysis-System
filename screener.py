# ─────────────────────────────────────────────────────────────────────────────
#  screener.py  —  Fetch top gainers and/or losers from NSE
# ─────────────────────────────────────────────────────────────────────────────

import requests
import pandas as pd
import config
from login import HEADERS

# NSE's API blocks requests without a valid session cookie. We hit the
# homepage once at import to get that cookie, then reuse the same session
# for all subsequent API calls. Without this, every /api/ call returns 401.
_nse_session = requests.Session()
_nse_session.get(
    "https://www.nseindia.com",
    headers={"User-Agent": "Mozilla/5.0"},
    timeout=10
)

_NSE_HEADERS = {
    "User-Agent" : "Mozilla/5.0",
    "Referer"    : "https://www.nseindia.com/market-data/top-gainers-losers",
}


# ─── LOAD SECURITY MASTER ─────────────────────────────────────────────────────

def _load_security_master():
    import os
    # Always refresh the security master on each run. Dhan updates this list
    # daily (new listings, delistings, symbol changes). A stale file can
    # cause missed trades or orders rejected with "invalid security_id".
    if os.path.exists(config.SECURITY_CSV_PATH):
        os.remove(config.SECURITY_CSV_PATH)
        print(f"  🗑️  Deleted stale {config.SECURITY_CSV_PATH} — fetching fresh copy...")

    print(f"  📥 Downloading fresh security master from Dhan...")
    from login import dhan
    dhan.fetch_security_list("compact")
    print(f"  ✅ Security list downloaded.\n")

    df = pd.read_csv(config.SECURITY_CSV_PATH, low_memory=False)
    nse_eq = df[
        (df["SEM_EXM_EXCH_ID"]    == "NSE") &
        (df["SEM_INSTRUMENT_NAME"] == "EQUITY")
    ]
    symbol_to_id = dict(
        zip(nse_eq["SEM_TRADING_SYMBOL"], nse_eq["SEM_SMST_SECURITY_ID"])
    )
    eq_symbols = set(
        nse_eq[nse_eq["SEM_SERIES"] == "EQ"]["SEM_TRADING_SYMBOL"].tolist()
    )
    return symbol_to_id, eq_symbols


# ─── NSE FETCH ────────────────────────────────────────────────────────────────

def _fetch_nse(index_type: str) -> list:
    # NOTE: NSE's API literally uses the misspelled word "loosers" for losers.
    # Do NOT "fix" this string — changing it to "losers" will break the fetch.
    # Valid values: "gainers" | "loosers"
    try:
        r = _nse_session.get(
            f"https://www.nseindia.com/api/live-analysis-variations?index={index_type}",
            headers=_NSE_HEADERS,
            timeout=10
        )
        return r.json().get("allSec", {}).get("data", [])
    except Exception as e:
        print(f"  ❌ NSE fetch failed ({index_type}): {e}")
        return []


# ─── INTRADAY ELIGIBILITY CHECK ───────────────────────────────────────────────
#
# Dhan gives different leverage on different stocks for intraday. A stock with
# <5x leverage means our qty/buying-power math breaks (we assume full 5x in
# config). So we ask Dhan's margin calculator per stock and reject anything
# below MIN_LEVERAGE_REQUIRED. Without this check we'd get "insufficient
# margin" errors at order placement.

def _has_required_leverage(security_id: str, ltp: float) -> bool:
    payload = {
        "dhanClientId"    : config.CLIENT_ID,
        "exchangeSegment" : "NSE_EQ",
        "transactionType" : "BUY",
        "quantity"        : 1,
        "productType"     : "INTRADAY",
        "securityId"      : str(security_id),
        "price"           : float(ltp),
    }
    try:
        r = requests.post(
            "https://api.dhan.co/v2/margincalculator",
            json=payload,
            headers=HEADERS,
            timeout=8
        )
        if r.status_code != 200:
            return False
        leverage_str = str(r.json().get("leverage", "0")).upper().replace("X", "").strip()
        return float(leverage_str) >= config.MIN_LEVERAGE_REQUIRED
    except Exception:
        return False


# ─── FILTER AND RANK ONE SIDE ─────────────────────────────────────────────────

def _process_side(raw_stocks: list, side: str, count: int,
                  symbol_to_id: dict, eq_symbols: set) -> list:

    sorted_stocks = sorted(
        raw_stocks,
        key=lambda x: abs(x.get("perChange", 0) or x.get("pChange", 0)),
        reverse=True
    )

    results = []
    for stock in sorted_stocks:
        if len(results) >= count:
            break

        symbol = stock.get("symbol", "")
        ltp    = stock.get("ltp") or stock.get("lastPrice") or 0
        pct    = stock.get("perChange") or stock.get("pChange") or 0

        # NSE has quietly renamed this key multiple times. Try all known variants
        # so the volume filter doesn't silently reject every stock if NSE changes
        # their response shape again.
        volume = (
            stock.get("trade_quantity")
            or stock.get("tradedQuantity")
            or stock.get("quantityTraded")
            or stock.get("totalTradedVolume")
            or 0
        )
        if volume == 0:
            # One-time debug: prints the raw stock keys so we can spot a
            # renamed field in logs instead of silently dropping all stocks.
            print(f"  ⚠️  [{symbol}] No volume field found. Keys: {list(stock.keys())}")

        # ── Filters ──────────────────────────────────────────────────────────
        if abs(pct) < config.MIN_PCT_CHANGE:    continue   # weak gap
        if abs(pct) > config.MAX_PCT_CHANGE:    continue   # exhausted gap
        if ltp < config.MIN_LTP:                continue   # price too low
        if ltp > config.MAX_LTP:                continue   # price too high
        if volume < config.MIN_VOLUME:          continue   # thin stock
        if symbol not in eq_symbols:            continue   # not equity

        security_id = symbol_to_id.get(symbol)
        if not security_id:                     continue

        if not _has_required_leverage(str(security_id), float(ltp)):
            continue

        results.append({
            "symbol"      : symbol,
            "security_id" : str(int(security_id)),
            "ltp"         : float(ltp),
            "pct_change"  : float(pct),
            "volume"      : int(volume),
            "side"        : side,
        })

    return results


# ─── MAIN PUBLIC FUNCTION ─────────────────────────────────────────────────────

def get_top_movers() -> list:
    mode = config.SCREENER_MODE.upper()

    if mode not in ("BOTH", "GAINERS", "LOSERS"):
        print(f"  ❌ Invalid SCREENER_MODE '{config.SCREENER_MODE}'. Use: BOTH | GAINERS | LOSERS")
        return []

    symbol_to_id, eq_symbols = _load_security_master()
    results = []

    if mode in ("BOTH", "GAINERS"):
        raw = _fetch_nse("gainers")
        gainers = _process_side(raw, "GAINER", config.NUM_GAINERS, symbol_to_id, eq_symbols)
        results.extend(gainers)

    if mode in ("BOTH", "LOSERS"):
        raw = _fetch_nse("loosers")
        losers = _process_side(raw, "LOSER", config.NUM_LOSERS, symbol_to_id, eq_symbols)
        results.extend(losers)

    mode_label = {
        "BOTH"    : f"{config.NUM_GAINERS} Gainer(s) + {config.NUM_LOSERS} Loser(s)",
        "GAINERS" : f"{config.NUM_GAINERS} Gainer(s) only",
        "LOSERS"  : f"{config.NUM_LOSERS} Loser(s) only",
    }[mode]

    print(f"\n{'═'*64}")
    print(f"  SCREENER RESULTS  [{mode_label}]  —  {len(results)} stock(s) qualified")
    print(f"{'═'*64}")
    if results:
        for s in results:
            icon = "📈 GAINER" if s["side"] == "GAINER" else "📉 LOSER "
            vol  = f"{s['volume']:,}"
            print(f"  {icon}  {s['symbol']:<14}  LTP: ₹{s['ltp']:<8}  Change: {s['pct_change']:+.2f}%  Vol: {vol}")
    else:
        print("  ⚠️  No qualifying stocks found.")
    print(f"{'═'*64}\n")

    return results


if __name__ == "__main__":
    stocks = get_top_movers()
    print(stocks)