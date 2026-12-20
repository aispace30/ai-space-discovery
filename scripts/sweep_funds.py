import asyncio
import base64
from decimal import Decimal, InvalidOperation
import getpass
import json
import os
import secrets
import sys

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
import keyring
from xrpl.asyncio.clients import AsyncJsonRpcClient
from xrpl.asyncio.transaction import autofill_and_sign, submit_and_wait
from xrpl.core.addresscodec import is_valid_classic_address
from xrpl.models.amounts import IssuedCurrencyAmount
from xrpl.models.transactions import Payment
from xrpl.utils import xrp_to_drops
from xrpl.wallet import Wallet

from config.settings import (
    KEYRING_SERVICE,
    XRPL_RPC,
    get_enabled_assets,
    get_encrypted_seed,
    get_receiving_wallet,
)

PBKDF2_ITERATIONS = 600_000

def _derive_fernet_key(password: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=PBKDF2_ITERATIONS,
    )
    return base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8")))

def encrypt_seed_with_password(seed: str, password: str) -> str:
    salt = os.urandom(16)
    f = Fernet(_derive_fernet_key(password, salt))
    token = f.encrypt(seed.encode("utf-8")).decode("ascii")
    payload = {
        "v": 1,
        "salt": base64.b64encode(salt).decode("ascii"),
        "token": token,
    }
    return json.dumps(payload, separators=(",", ":"))

def decrypt_seed_with_password(encrypted_blob: str, password: str) -> str:
    try:
        payload = json.loads(encrypted_blob)
        salt = base64.b64decode(payload["salt"])
        token = payload["token"].encode("ascii")
        f = Fernet(_derive_fernet_key(password, salt))
        return f.decrypt(token).decode("utf-8")
    except (KeyError, ValueError, InvalidToken) as exc:
        raise ValueError("Invalid password or corrupted encrypted seed") from exc

def parse_positive_decimal(raw: str) -> Decimal:
    try:
        val = Decimal(raw.strip())
    except InvalidOperation as exc:
        raise ValueError("Amount must be a valid decimal number") from exc
    if not val.is_finite() or val <= 0:
        raise ValueError("Amount must be greater than zero")
    return val

def build_payment_tx(
    source_address: str,
    destination_address: str,
    symbol: str,
    amount_str: str,
    destination_tag: int | None = None,
) -> Payment:
    if not is_valid_classic_address(source_address):
        raise ValueError(f"Invalid source XRPL address: {source_address}")
    if not is_valid_classic_address(destination_address):
        raise ValueError(f"Invalid destination XRPL address: {destination_address}")

    enabled = get_enabled_assets()
    sym = symbol.strip().upper()
    if sym not in enabled:
        raise ValueError(f"Unsupported or disabled asset: {sym}")

    amount_dec = parse_positive_decimal(amount_str)
    asset_cfg = enabled[sym]

    if sym == "XRP":
        tx_amount: str | IssuedCurrencyAmount = xrp_to_drops(amount_dec)
    else:
        assert asset_cfg.issuer is not None
        tx_amount = IssuedCurrencyAmount(
            currency=asset_cfg.currency,
            issuer=asset_cfg.issuer,
            value=format(amount_dec.normalize(), "f"),
        )

    return Payment(
        account=source_address,
        destination=destination_address,
        amount=tx_amount,
        destination_tag=destination_tag,
    )

def create_new_wallet_and_store() -> None:
    print("\n=== Generate Brand-New XRPL Receiving Wallet ===")
    pw1 = getpass.getpass("Create a strong secret password (for sweeping funds out later): ")
    if len(pw1) < 12:
        print("Error: Password must be at least 12 characters.")
        sys.exit(1)
    pw2 = getpass.getpass("Confirm secret password: ")
    if pw1 != pw2:
        print("Error: Passwords do not match.")
        sys.exit(1)

    wallet = Wallet.create()
    hmac_secret = secrets.token_hex(32)
    encrypted_seed = encrypt_seed_with_password(wallet.seed, pw1)

    keyring.set_password(KEYRING_SERVICE, "xrpl_wallet", wallet.classic_address)
    keyring.set_password(KEYRING_SERVICE, "xrpl_encrypted_seed", encrypted_seed)
    keyring.set_password(KEYRING_SERVICE, "tap_prv_secret", hmac_secret)

    print("\n" + "=" * 64)
    print("IMPORTANT: ONE-TIME XRPL SEED BACKUP (WRITE THIS DOWN OFFLINE)")
    print("This seed will NEVER be displayed again by this software.")
    print("=" * 64)
    print(f"Public Receiving Address : {wallet.classic_address}")
    print(f"One-Time Family Seed     : {wallet.seed}")
    print("=" * 64)
    input("\nPress Enter once you have safely written down your seed to clear screen...")
    os.system("clear")
    print(f"New wallet {wallet.classic_address} encrypted & saved in GNOME Keyring ({KEYRING_SERVICE}).")
    print("Note: Remember to activate this XRPL address with at least 1 XRP reserve before receiving tokens.")

async def sweep_xrpl_funds() -> None:
    enabled = get_enabled_assets()
    source_addr = get_receiving_wallet()
    enc_seed = get_encrypted_seed()

    print("\n=== Sweep Funds Out of AI-Space Wallet ===")
    print(f"Source AI-Space Wallet : {source_addr}")
    print("Supported assets       :", ", ".join(enabled.keys()))

    symbol = input("Asset symbol to sweep (e.g. XRP, RLUSD, USDC): ").strip().upper()
    destination = input("Safe destination XRPL address (r...): ").strip()
    tag_raw = input("Destination Tag (press Enter if none): ").strip()
    dest_tag = int(tag_raw) if tag_raw.isdigit() else None
    if tag_raw and dest_tag is None:
        print("Error: Destination Tag must be a positive integer.")
        sys.exit(1)

    amount_raw = input(f"Amount of {symbol} to send: ").strip()
    password = getpass.getpass("Enter your secret sweep password: ")

    try:
        seed = decrypt_seed_with_password(enc_seed, password)
        wallet = Wallet.from_seed(seed)
        if wallet.classic_address != source_addr:
            raise ValueError("Decrypted wallet address does not match stored public address")
        payment = build_payment_tx(
            source_address=wallet.classic_address,
            destination_address=destination,
            symbol=symbol,
            amount_str=amount_raw,
            destination_tag=dest_tag,
        )
    except Exception as exc:
        print(f"Error: {exc}")
        sys.exit(1)

    print(f"\nSubmitting {amount_raw} {symbol} from {wallet.classic_address} -> {destination}...")
    client = AsyncJsonRpcClient(XRPL_RPC)
    signed_tx = await autofill_and_sign(payment, client, wallet)
    response = await submit_and_wait(signed_tx, client)
    result = response.result
    tx_result = result.get("meta", {}).get("TransactionResult", "UNKNOWN")
    tx_hash = result.get("hash", "N/A")
    print(f"Status: {tx_result} | XRPL Tx Hash: {tx_hash}")

def main() -> None:
    print("AI-Space XRPL Zero-Exposure Wallet Manager")
    print("1) Generate brand-new XRPL wallet (one-time seed display + password encryption)")
    print("2) Sweep funds out to safe wallet (requires your secret password)")
    choice = input("Select option [1/2]: ").strip()
    if choice == "1":
        create_new_wallet_and_store()
    elif choice == "2":
        asyncio.run(sweep_xrpl_funds())
    else:
        print("Invalid selection.")

if __name__ == "__main__":
    main()

