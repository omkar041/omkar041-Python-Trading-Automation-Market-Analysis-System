# ─────────────────────────────────────────────────────────────────────────────
#  auto_login.py  —  Auto-generates Dhan access token using TOTP
#
#  Called automatically by main.py before anything else runs.
#  Saves fresh token to access_token.txt
#  config.py reads token from that file.
#
#  You never need to manually update ACCESS_TOKEN again.
# ─────────────────────────────────────────────────────────────────────────────

import time
import pyotp
import requests

# ─────────────────────────────────────────────────────────────────────────────
#  👉 ADD YOUR OWN DHAN CREDENTIALS BELOW (replace the "XXX" placeholders)
#
#  Where to find these:
#    DHAN_CLIENT_ID → Dhan app → Profile → Client ID
#    DHAN_PIN       → Your 6-digit Dhan login PIN
#    TOTP_SECRET    → Dhan app → Settings → DhanHQ Trading APIs → Generate
#                     → Scan QR with an authenticator app AND copy the
#                       32-char secret key (shown once — save it!)
# ─────────────────────────────────────────────────────────────────────────────
DHAN_CLIENT_ID = "XXX"      # 👈 add your own
DHAN_PIN       = "XXX"      # 👈 add your own
TOTP_SECRET    = "XXX"      # 👈 add your own
TOKEN_FILE     = "access_token.txt"


# Retry behaviour — tuned so transient network blips / slow Dhan responses
# don't leave us with a stale (expired) token at 10:30. Total worst-case
# wait: MAX_ATTEMPTS × REQUEST_TIMEOUT  +  (MAX_ATTEMPTS-1) × RETRY_GAP
# = 5 × 30 + 4 × 10 = 190 seconds. Scheduler has 2+ hours of buffer, so
# we're very safe within it.
MAX_ATTEMPTS    = 5
REQUEST_TIMEOUT = 30    # was 10 — 10s wasn't enough on slow mornings
RETRY_GAP       = 10    # seconds between retries


def generate_token() -> str | None:
    """
    Generates a fresh Dhan access token using TOTP.
    Saves it to access_token.txt.
    Returns the token string, or None after MAX_ATTEMPTS failures.
    """
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            # Generate a FRESH TOTP code for each attempt.
            # TOTP rotates every 30s, so if an earlier attempt hit a timeout
            # and we retry 30+ seconds later, the old OTP would be invalid.
            totp        = pyotp.TOTP(TOTP_SECRET)
            current_otp = totp.now()

            # Call Dhan auth API
            response = requests.post(
                "https://auth.dhan.co/app/generateAccessToken",
                params={
                    "dhanClientId": DHAN_CLIENT_ID,
                    "pin"         : DHAN_PIN,
                    "totp"        : current_otp,
                },
                timeout=REQUEST_TIMEOUT
            )
            data = response.json()

            if response.status_code == 200 and "accessToken" in data:
                token = data["accessToken"]

                # Save to file
                with open(TOKEN_FILE, "w") as f:
                    f.write(token)

                print(f"✅ Token generated | Expires: {data.get('expiryTime', 'N/A')}")
                return token

            # Auth rejected by server (bad PIN / bad TOTP / etc.).
            # No point retrying these — they won't fix themselves.
            print(f"❌ Token generation failed: {data.get('remarks', data)}")
            return None

        except requests.exceptions.Timeout:
            print(f"⚠️  Attempt {attempt}/{MAX_ATTEMPTS}: Dhan auth timed out after {REQUEST_TIMEOUT}s")
        except requests.exceptions.ConnectionError as e:
            print(f"⚠️  Attempt {attempt}/{MAX_ATTEMPTS}: Connection error — {e}")
        except Exception as e:
            print(f"⚠️  Attempt {attempt}/{MAX_ATTEMPTS}: {type(e).__name__} — {e}")

        if attempt < MAX_ATTEMPTS:
            print(f"   Retrying in {RETRY_GAP}s...")
            time.sleep(RETRY_GAP)

    print(f"❌ Token generation failed after {MAX_ATTEMPTS} attempts")
    return None


def load_token() -> str | None:
    """
    Reads token from access_token.txt.
    Returns token string or None if file missing.
    """
    try:
        with open(TOKEN_FILE, "r") as f:
            token = f.read().strip()
            if token:
                return token
    except FileNotFoundError:
        pass
    return None


if __name__ == "__main__":
    generate_token()