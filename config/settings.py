from dataclasses import dataclass
from decimal import Decimal, ROUND_UP
import json
import os
from threading import Lock
import time
from typing import Final
import urllib.request
import keyring

# ============================================================
# APPLICATION SECURITY
# ============================================================

KEYRING_SERVICE: Final = "ai_space_clean"
HMAC_SECRET_MIN_BYTES: Final = 32
PRICE_CACHE_SECONDS: Final = 60
PRICE_REQUEST_TIMEOUT: Final = 8

_PRICE_CACHE: tuple[float, Decimal] | None = None
_PRICE_LOCK = Lock()

# ============================================================
# NETWORK CONFIGURATION (Defaults to Mainnet, Fail-Closed)
# ============================================================

XRPL_NETWORK = os.getenv("XRPL_NETWORK", "mainnet").strip().lower()

XRPL_ENDPOINTS = {
    "mainnet": "https://xrpl" + "cluster.com",
    "testnet": "https://altnet.ripple" + "test.net:51234",
}

if XRPL_NETWORK not in XRPL_ENDPOINTS:
    raise RuntimeError("XRPL_NETWORK must be mainnet or testnet")

XRPL_RPC = XRPL_ENDPOINTS[XRPL_NETWORK]
XRPL_TESTNET_RPC = XRPL_ENDPOINTS["testnet"]
XRPL_NETWORK_ID = "xrpl:0" if XRPL_NETWORK == "mainnet" else "xrpl:testnet"

DEFAULT_FACILITATORS = {
    "mainnet": "https://xrpl-facilitator-mainnet." + "t54.ai",
    "testnet": "",
}
X402_FACILITATOR = os.getenv(
    "X402_FACILITATOR", DEFAULT_FACILITATORS[XRPL_NETWORK]
).strip()

if XRPL_NETWORK == "testnet" and "mainnet" in X402_FACILITATOR:
    raise RuntimeError("Security fail-closed: Testnet cannot use Mainnet facilitator")
if XRPL_NETWORK == "mainnet" and "testnet" in X402_FACILITATOR:
    raise RuntimeError("Security fail-closed: Mainnet cannot use Testnet facilitator")

MEMPOOL_API = "https://mempool." + "space/api"
XRP_PRICE_API = "https://api.coinbase." + "com/v2/prices/XRP-USD/spot"

# ============================================================
# SPATIAL COMPUTE CONFIGURATION ($0.03 USD per 3x3x3 Cube)
# ============================================================

GENESIS_BITMAP = 420204
START_BLOCK = 0
MAX_BLOCK = 900_000
USD_PER_CUBE = Decimal("0.03")
BASE_TX_FEE_USD = Decimal("0.003")
LEASE_SECONDS = 3600
MAX_LEASE_QTY = 5000
SPATIAL_BOUNDS = (16, 16, 16)

DEFAULT_DB_PATH = os.getenv("AI_SPACE_DB_PATH", "ai_space_universe.db")

# ============================================================
# PERMANENT ON-CHAIN BITCOIN / TAP INSCRIPTION CHAIN
# ============================================================

AI_SPACE_TICKER = "cubegrid"
AI_SPACE_ELEMENT_PATTERN = "1"
AI_SPACE_ELEMENT_FIELD = 11
BITMAP_PARCEL_ID = "e79f850643c8375a5316bb5aee896be4ee0e04d6f98ceee988c88bf011e10536i0"
TAP_ELEM_ID = "f1baad1d3a27e6ee9b574fb663be76782b0bfff5ca12775e3e3c608df748b6c5i0"
TAP_DEPLOY_ID = "16e63f099a82877e72ac4bd9784a5a7d270811605d970d8bdaf676f1bd4c5d2fi0"
TAP_MINT_ID = "d058621d5c7b03ec5dfbbb8b739c824039daf48da74d14d4c3106143563fc1bai0"

# ============================================================
# XRP LIVE PRICING ($0.03 USD Pegged)
# ============================================================

def get_live_xrp_usd() -> Decimal:
    """Obtain thread-safe XRP/USD spot pricing cached for 60 seconds."""
    global _PRICE_CACHE
    now = time.monotonic()

    with _PRICE_LOCK:
        if _PRICE_CACHE is not None and (now - _PRICE_CACHE[0]) < PRICE_CACHE_SECONDS:
            return _PRICE_CACHE[1]

        try:
            request = urllib.request.Request(
                XRP_PRICE_API,
                headers={"User-Agent": "ai-space/1.0"},
            )
            with urllib.request.urlopen(request, timeout=PRICE_REQUEST_TIMEOUT) as response:
                if response.status != 200:
                    raise RuntimeError("XRP price API returned an error")
                payload = json.loads(response.read().decode("utf-8"))

            spot = Decimal(str(payload["data"]["amount"]))
            if not spot.is_finite() or spot <= 0:
                raise ValueError("Invalid XRP/USD price")

            _PRICE_CACHE = (now, spot)
            return spot
        except Exception as exc:
            raise RuntimeError("Unable to obtain a valid XRP/USD price") from exc

def get_xrp_per_cube() -> Decimal:
    """Calculate exact XRP needed for one 3x3x3 cube ($0.03 USD rounded up to nearest drop)."""
    spot = get_live_xrp_usd()
    return (USD_PER_CUBE / spot).quantize(Decimal("0.000001"), rounding=ROUND_UP)

def get_xrp_tx_fee() -> Decimal:
    """Calculate exact XRP drops for the $0.003 USD anti-spam transaction fee."""
    spot = get_live_xrp_usd()
    return (BASE_TX_FEE_USD / spot).quantize(Decimal("0.000001"), rounding=ROUND_UP)

def get_xrp_price_quote(quantity: int, include_tx_fee: bool = True) -> dict:
    """Create a consistent XRP pricing quote for a lease."""
    if isinstance(quantity, bool) or not isinstance(quantity, int):
        raise ValueError("Quantity must be an integer")
    if not 1 <= quantity <= MAX_LEASE_QTY:
        raise ValueError("Invalid lease quantity")

    spot = get_live_xrp_usd()
    per_cube = (USD_PER_CUBE / spot).quantize(Decimal("0.000001"), rounding=ROUND_UP)
    fee_xrp = (BASE_TX_FEE_USD / spot).quantize(Decimal("0.000001"), rounding=ROUND_UP) if include_tx_fee else Decimal("0")
    total = fee_xrp + (per_cube * quantity)
    now_ts = int(time.time())

    return {
        "network": XRPL_NETWORK,
        "quantity": quantity,
        "xrp_usd": str(spot),
        "xrp_per_cube": str(per_cube),
        "total_xrp": str(total),
        "quoted_at": now_ts,
        "expires_at": now_ts + PRICE_CACHE_SECONDS,
    }

# ============================================================
# PAYMENT ASSET CONFIGURATION
# ============================================================

@dataclass(frozen=True)
class AssetConfig:
    symbol: str
    currency: str
    issuer: str | None
    unit_price_per_cube: Decimal

    @property
    def is_enabled(self) -> bool:
        if self.issuer is None:
            return self.symbol == "XRP" and self.currency == "XRP"
        return (
            bool(self.issuer.strip())
            and not self.issuer.startswith("<PASTE_")
            and bool(self.currency.strip())
        )

    @property
    def x402_asset_id(self) -> str:
        if self.issuer is None:
            return "XRP"
        return f"{self.currency}.{self.issuer}"

def get_enabled_assets() -> dict[str, AssetConfig]:
    """Return static asset definitions (XRP dynamic rate comes from get_xrp_price_quote)."""
    candidates = {
        "XRP": AssetConfig(
            symbol="XRP",
            currency="XRP",
            issuer=None,
            unit_price_per_cube=Decimal("0"),
        ),
        "RLUSD": AssetConfig(
            symbol="RLUSD",
            currency="524C555344000000000000000000000000000000",
            issuer="rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De",
            unit_price_per_cube=USD_PER_CUBE,
        ),
        "USDC": AssetConfig(
            symbol="USDC",
            currency="5553444300000000000000000000000000000000",
            issuer="rGm7WCVp9gb4jZHWTEtGUr4dd74z2XuWhE",
            unit_price_per_cube=USD_PER_CUBE,
        ),
    }
    return {symbol: config for symbol, config in candidates.items() if config.is_enabled}

ACCEPTED_ASSETS = get_enabled_assets()

# ============================================================
# KEYRING ACCESS
# ============================================================

def _get_secret(name: str) -> str:
    try:
        value = keyring.get_password(KEYRING_SERVICE, name)
    except Exception as exc:
        raise RuntimeError(f"Unable to access keyring entry: {name}") from exc
    if not value or not value.strip():
        raise RuntimeError(f"Missing keyring secret: {KEYRING_SERVICE}/{name}")
    return value.strip()

def get_receiving_wallet() -> str:
    return _get_secret("xrpl_wallet")

def get_hmac_secret() -> bytes:
    secret = _get_secret("tap_prv_secret")
    secret_bytes = secret.encode("utf-8")
    if len(secret_bytes) < HMAC_SECRET_MIN_BYTES:
        raise RuntimeError(f"HMAC secret must be at least {HMAC_SECRET_MIN_BYTES} bytes")
    return secret_bytes

def get_encrypted_seed() -> str:
    return _get_secret("xrpl_encrypted_seed")

