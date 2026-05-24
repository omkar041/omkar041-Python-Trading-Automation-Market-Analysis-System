# ─────────────────────────────────────────────────────────────────────────────
#  telegram_notify.py  —  Sends trade notifications to your Telegram
#
#  Setup (one time):
#    1. Message @BotFather on Telegram → /newbot → get BOT_TOKEN
#    2. Message your bot once
#    3. Open: https://api.telegram.org/bot<BOT_TOKEN>/getUpdates
#    4. Copy your chat_id from the response → paste below
# ─────────────────────────────────────────────────────────────────────────────

import requests

# ─────────────────────────────────────────────────────────────────────────────
#  👉 ADD YOUR OWN TELEGRAM CREDENTIALS BELOW (replace the "XXX" placeholders)
#
#  If you don't want Telegram notifications, leave as "XXX" — the algo will
#  skip silently and keep running without notifications.
# ─────────────────────────────────────────────────────────────────────────────
BOT_TOKEN = "XXX"      # 👈 add your own — from @BotFather
CHAT_ID   = "XXX"      # 👈 add your own — your personal chat id


def send(message: str):
    """Sends a message to your Telegram. Silent fail if no internet."""
    if BOT_TOKEN == "XXX" or BOT_TOKEN == "YOUR_BOT_TOKEN_HERE":
        return   # not configured yet — skip silently

    try:
        requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": CHAT_ID, "text": message, "parse_mode": "HTML"},
            timeout=5
        )
    except Exception:
        pass   # never crash the algo because of telegram


# ── Pre-built message templates ───────────────────────────────────────────────

def notify_entry(symbol: str, signal: str, entry_price: float,
                 qty: int, sl: float, target: float):
    direction = "📈 LONG" if signal == "LONG" else "📉 SHORT"
    send(
        f"<b>🚀 ENTRY</b>\n"
        f"Stock   : <b>{symbol}</b>\n"
        f"Signal  : {direction}\n"
        f"Entry   : ₹{entry_price}\n"
        f"Qty     : {qty}\n"
        f"SL      : ₹{sl}\n"
        f"Target  : ₹{target}"
    )


def notify_exit(symbol: str, signal: str, entry_price: float,
                exit_price: float, qty: int, pnl: float, reason: str):
    emoji = "🎯" if "TARGET" in reason else "🛑" if "SL" in reason else "⏰"
    send(
        f"<b>{emoji} EXIT — {reason}</b>\n"
        f"Stock   : <b>{symbol}</b>\n"
        f"Entry   : ₹{entry_price}\n"
        f"Exit    : ₹{exit_price}\n"
        f"Qty     : {qty}\n"
        f"P&amp;L : <b>₹{pnl:+.2f}</b>"
    )


def notify_no_trade(reason: str):
    send(f"⏸️ <b>NO TRADE TODAY</b>\n{reason}")


def notify_daily_summary(trades: list):
    if not trades:
        send("📊 <b>Daily Summary</b>\nNo trades today.")
        return

    total_pnl = sum(t.get("gross_pnl", 0) for t in trades)
    wins  = sum(1 for t in trades if t.get("gross_pnl", 0) > 0)
    loses = len(trades) - wins
    emoji = "✅" if total_pnl > 0 else "❌"

    lines = [f"📊 <b>Daily Summary {emoji}</b>"]
    for t in trades:
        icon = "✅" if t.get("gross_pnl", 0) > 0 else "❌"
        lines.append(
            f"{icon} {t.get('symbol')} {t.get('signal')}  "
            f"₹{t.get('gross_pnl', 0):+.2f}  [{t.get('exit_reason','')}]"
        )
    lines.append(f"\nTotal P&amp;L : <b>₹{total_pnl:+.2f}</b>")
    lines.append(f"W/L           : {wins}/{loses}")

    send("\n".join(lines))