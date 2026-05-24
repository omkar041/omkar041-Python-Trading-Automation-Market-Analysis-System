# ─────────────────────────────────────────────────────────────────────────────
#  login.py  —  Creates the single shared Dhan connection
#
#  Every other file does:  from login import dhan, HEADERS
#  This file runs ONCE when first imported. No credentials anywhere else.
# ─────────────────────────────────────────────────────────────────────────────

from dhanhq import dhanhq
import config

# ── Single Dhan SDK object — shared across the entire project ─────────────────
dhan = dhanhq(config.CLIENT_ID, config.ACCESS_TOKEN)

# ── Raw HTTP headers — used by screener.py and broker.py for direct API calls ─
HEADERS = {
    "Accept"        : "application/json",
    "Content-Type"  : "application/json",
    "access-token"  : config.ACCESS_TOKEN,
    "client-id"     : config.CLIENT_ID,
}

print(f"✅ Dhan login ready | Client: {config.CLIENT_ID}")