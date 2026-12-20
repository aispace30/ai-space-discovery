import base64
import binascii
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import time
from typing import Any
import urllib.error
import urllib.request

from fastapi import HTTPException
from xrpl.core.binarycodec import decode as xrpl_decode_tx
from xrpl.utils import drops_to_xrp

from config.settings import (
    BASE_TX_FEE_USD,
    LEASE_SECONDS,
    MAX_LEASE_QTY,
    USD_PER_CUBE,
    X402_FACILITATOR,
    XRPL_NETWORK_ID,
    XRPL_RPC,
    get_enabled_assets,
    get_hmac_secret,
    get_receiving_wallet,
    get_xrp_price_quote,
)

MAX_HTTP_RESPONSE_BYTES = 1_048_576


def build_payment_requirements(
    quantity: int,
    resource_url: str,
    pay_to: str | None = None,
    include_tx_fee: bool = True,
) -> list[dict[str, Any]]:
    if isinstance(quantity, bool) or not isinstance(quantity, int) or not 1 <= quantity <= MAX_LEASE_QTY:
        raise HTTPException(
            status_code=400,
            detail=f"Quantity must be an integer between 1 and {MAX_LEASE_QTY}",
        )

    wallet = pay_to or get_receiving_wallet()
    enabled = get_enabled_assets()
    requirements: list[dict[str, Any]] = []

    for sym, cfg in enabled.items():
        if sym == "XRP":
            quote = get_xrp_price_quote(quantity, include_tx_fee=include_tx_fee)
            amount_str = quote["total_xrp"]
            unit_desc = f"${USD_PER_CUBE} USD/CU"
        else:
            fee = BASE_TX_FEE_USD if include_tx_fee else Decimal("0")
            total_amount = (fee + (cfg.unit_price_per_cube * Decimal(quantity))).normalize()
            amount_str = format(total_amount, "f")
            unit_desc = f"${cfg.unit_price_per_cube} {sym}/CU"

        requirements.append(
            {
                "scheme": "exact",
                "network": XRPL_NETWORK_ID,
                "maxAmountRequired": amount_str,
                "asset": cfg.x402_asset_id,
                "assetSymbol": sym,
                "payTo": wallet,
                "resource": resource_url,
                "description": (
                    f"AI-to-AI Lease: {quantity} x 3x3x3 Bitmap Compute Unit(s) "
                    f"for {LEASE_SECONDS}s ({unit_desc})"
                ),
                "mimeType": "application/json",
                "maxTimeoutSeconds": 60,
            }
        )
    return requirements


def _decode_x_payment_header(payment_header: str) -> dict[str, Any]:
    if not payment_header or len(payment_header) > 32_768:
        raise HTTPException(status_code=400, detail="Invalid or oversized X-PAYMENT header")

    try:
        raw_bytes = base64.b64decode(payment_header, validate=True)
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Malformed base64/JSON in X-PAYMENT") from exc

    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="X-PAYMENT payload must be a JSON object")

    return payload


def _extract_and_verify_signed_tx(
    payload: dict[str, Any],
    expected_wallet: str,
    matched_req: dict[str, Any],
) -> tuple[str, str]:
    """Decode mandatory signed XRPL tx blob and verify its fields before settlement."""
    inner = payload.get("payload") if isinstance(payload.get("payload"), dict) else payload
    raw_blob = (
        inner.get("signedTransaction")
        or inner.get("tx_blob")
        or payload.get("signedTransaction")
        or payload.get("tx_blob")
    )
    if not isinstance(raw_blob, str) or not raw_blob.strip():
        raise HTTPException(status_code=400, detail="Missing signed XRPL transaction binding")

    clean_blob = raw_blob.strip()
    try:
        decoded_tx = xrpl_decode_tx(clean_blob)
        expected_hash = hashlib.sha512(bytes.fromhex("53545800" + clean_blob)).hexdigest()[:64].upper()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid signed XRPL transaction blob in X-PAYMENT") from exc

    if not isinstance(decoded_tx, dict):
        raise HTTPException(status_code=400, detail="Decoded XRPL transaction must be an object")

    expected_sender = str(decoded_tx.get("Account") or "").strip()
    if not expected_sender:
        raise HTTPException(status_code=400, detail="Signed XRPL transaction missing Account")

    if decoded_tx.get("TransactionType") != "Payment":
        raise HTTPException(status_code=400, detail="Signed XRPL transaction must be a Payment")

    if decoded_tx.get("Destination") != expected_wallet:
        raise HTTPException(status_code=402, detail="Signed XRPL Destination does not match receiving wallet")

    tx_amount = decoded_tx.get("Amount")
    expected_symbol = matched_req["assetSymbol"]
    required_amount = Decimal(str(matched_req["maxAmountRequired"]))

    if expected_symbol == "XRP":
        if not isinstance(tx_amount, str) or not tx_amount.isdigit():
            raise HTTPException(status_code=400, detail="Signed XRPL transaction Amount must be native XRP drops")
        signed_dec = Decimal(str(drops_to_xrp(tx_amount)))
    else:
        cfg = get_enabled_assets().get(expected_symbol)
        if cfg is None or not isinstance(tx_amount, dict):
            raise HTTPException(status_code=400, detail="Signed XRPL transaction Amount must be an issued token")
        if tx_amount.get("currency") != cfg.currency or tx_amount.get("issuer") != cfg.issuer:
            raise HTTPException(status_code=402, detail="Signed XRPL token currency or issuer mismatch")
        try:
            signed_dec = Decimal(str(tx_amount.get("value", "0")))
        except (InvalidOperation, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Invalid signed token amount") from exc

    if not signed_dec.is_finite() or signed_dec < required_amount:
        raise HTTPException(
            status_code=402,
            detail=f"Signed XRPL amount ({signed_dec}) is less than required ({required_amount})",
        )

    return expected_hash, expected_sender


def _match_requirement(
    payload: dict[str, Any],
    requirements: list[dict[str, Any]],
    expected_wallet: str,
) -> dict[str, Any]:
    """Strictly match an AI agent's payment payload against server-generated requirements."""
    inner = payload.get("payload")
    if not isinstance(inner, dict):
        inner = payload

    claimed_asset = str(payload.get("asset") or inner.get("asset") or "").strip()
    claimed_pay_to = str(payload.get("payTo") or inner.get("payTo") or "").strip()
    claimed_amount_raw = (
        payload.get("amount") if "amount" in payload else inner.get("amount")
    )

    if not claimed_pay_to:
        raise HTTPException(status_code=400, detail="Missing payment destination")

    if claimed_pay_to != expected_wallet:
        raise HTTPException(status_code=402, detail="Payment destination mismatch")

    if not claimed_asset:
        raise HTTPException(status_code=400, detail="Missing payment asset")

    if claimed_amount_raw is None:
        raise HTTPException(status_code=400, detail="Missing payment amount")

    try:
        paid = Decimal(str(claimed_amount_raw))
    except (InvalidOperation, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid payment amount") from exc

    if not paid.is_finite() or paid <= 0:
        raise HTTPException(status_code=400, detail="Payment amount must be positive and finite")

    matched = next(
        (req for req in requirements if claimed_asset in (req["asset"], req["assetSymbol"])),
        None,
    )
    if matched is None:
        raise HTTPException(status_code=402, detail=f"Unsupported XRPL asset: {claimed_asset}")

    required = Decimal(str(matched["maxAmountRequired"]))
    if paid < required:
        raise HTTPException(
            status_code=402,
            detail=f"Insufficient payment: got {paid}, required {required} {matched['assetSymbol']}",
        )

    return matched


def _post_json_bounded(url: str, payload_bytes: bytes, timeout: int, service_name: str) -> dict[str, Any]:
    req = urllib.request.Request(
        url,
        data=payload_bytes,
        headers={"Content-Type": "application/json", "User-Agent": "ai-space-x402/0.2"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_HTTP_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        err_body = exc.read(4096).decode("utf-8", errors="replace")
        raise HTTPException(
            status_code=402,
            detail=f"{service_name} rejected request ({exc.code}): {err_body}",
        ) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise HTTPException(
            status_code=502,
            detail=f"{service_name} network error: {exc}",
        ) from exc

    if len(raw) > MAX_HTTP_RESPONSE_BYTES:
        raise HTTPException(status_code=502, detail=f"{service_name} response exceeded size limit")

    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=502, detail=f"Invalid JSON from {service_name}") from exc

    if not isinstance(parsed, dict):
        raise HTTPException(status_code=502, detail=f"Unexpected response structure from {service_name}")

    return parsed


def verify_tx_on_xrpl_ledger(
    tx_hash: str,
    expected_wallet: str,
    expected_symbol: str,
    required_amount: Decimal,
    expected_sender: str | None = None,
    rpc_url: str = XRPL_RPC,
) -> Decimal:
    """Independently query XRPL ledger (tx RPC) to verify validated delivered_amount."""
    rpc_body = json.dumps(
        {"method": "tx", "params": [{"transaction": tx_hash, "binary": False}]}
    ).encode("utf-8")
    rpc_data = _post_json_bounded(rpc_url, rpc_body, timeout=15, service_name="XRPL RPC")

    result = rpc_data.get("result")
    if not isinstance(result, dict) or result.get("status") == "error":
        raise HTTPException(status_code=402, detail="XRPL RPC error or transaction not found")

    if not result.get("validated"):
        raise HTTPException(status_code=402, detail="XRPL transaction is not yet validated on ledger")

    returned_hash = str(result.get("hash") or "").strip().upper()
    if returned_hash and returned_hash != tx_hash:
        raise HTTPException(status_code=502, detail="XRPL RPC returned mismatched transaction hash")

    tx_json = result.get("tx_json") if "tx_json" in result else result
    meta = result.get("meta")

    if not isinstance(tx_json, dict):
        raise HTTPException(status_code=502, detail="Invalid XRPL transaction response")

    if not isinstance(meta, dict):
        raise HTTPException(status_code=502, detail="Invalid XRPL transaction metadata")

    if tx_json.get("TransactionType") != "Payment":
        raise HTTPException(status_code=402, detail="Settled XRPL transaction is not a Payment")
    if tx_json.get("Destination") != expected_wallet:
        raise HTTPException(status_code=402, detail="On-chain XRPL Destination does not match receiving wallet")
    if expected_sender and tx_json.get("Account") != expected_sender:
        raise HTTPException(status_code=402, detail="On-chain XRPL sender does not match signed payment payload")
    if meta.get("TransactionResult") != "tesSUCCESS":
        raise HTTPException(status_code=402, detail=f"On-chain XRPL transaction failed: {meta.get('TransactionResult')}")

    delivered = meta.get("delivered_amount")
    if delivered is None:
        raise HTTPException(status_code=402, detail="Missing delivered_amount in XRPL transaction metadata")

    if expected_symbol == "XRP":
        if not isinstance(delivered, str) or not delivered.isdigit():
            raise HTTPException(status_code=402, detail="On-chain delivered asset is not native XRP")
        delivered_dec = Decimal(delivered) / Decimal("1000000")
    else:
        cfg = get_enabled_assets().get(expected_symbol)
        if cfg is None or not isinstance(delivered, dict):
            raise HTTPException(status_code=402, detail="On-chain delivered asset is not the expected token")
        if delivered.get("currency") != cfg.currency or delivered.get("issuer") != cfg.issuer:
            raise HTTPException(status_code=402, detail="On-chain token currency or issuer mismatch")
        try:
            delivered_dec = Decimal(str(delivered.get("value", "0")))
        except (InvalidOperation, ValueError) as exc:
            raise HTTPException(status_code=502, detail="Invalid token delivered_amount value") from exc

    if not delivered_dec.is_finite() or delivered_dec <= 0:
        raise HTTPException(status_code=402, detail="On-chain delivered_amount must be positive and finite")

    if delivered_dec < required_amount:
        raise HTTPException(
            status_code=402,
            detail=f"On-chain delivered_amount ({delivered_dec}) is less than required ({required_amount})",
        )
    return delivered_dec


def settle_x402_payment(
    payment_header: str,
    quantity: int,
    resource_url: str,
    facilitator_url: str = X402_FACILITATOR,
    include_tx_fee: bool = True,
) -> dict[str, Any]:
    if not facilitator_url:
        raise HTTPException(status_code=500, detail="X402_FACILITATOR is not configured")

    expected_wallet = get_receiving_wallet()
    requirements = build_payment_requirements(
        quantity,
        resource_url,
        pay_to=expected_wallet,
        include_tx_fee=include_tx_fee,
    )
    payload = _decode_x_payment_header(payment_header)

    version = payload.get("x402Version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise HTTPException(status_code=400, detail="Unsupported x402 protocol version")

    matched_req = _match_requirement(payload, requirements, expected_wallet)
    expected_tx_hash, expected_sender = _extract_and_verify_signed_tx(
        payload, expected_wallet, matched_req
    )

    body = json.dumps(
        {
            "x402Version": version,
            "paymentPayload": payload,
            "paymentRequirements": matched_req,
        }
    ).encode("utf-8")

    result = _post_json_bounded(
        f"{facilitator_url.rstrip('/')}/settle",
        body,
        timeout=25,
        service_name="XRPL facilitator",
    )

    if result.get("success") is not True:
        raw_reason = str(result.get("errorReason") or "Settlement unsuccessful").strip()
        safe_reason = "".join(ch for ch in raw_reason if ch.isprintable())[:256]
        raise HTTPException(status_code=402, detail=f"XRPL payment settlement failed: {safe_reason}")

    tx_hash = str(result.get("transaction") or "").strip().upper()
    if len(tx_hash) != 64 or any(c not in "0123456789ABCDEF" for c in tx_hash):
        raise HTTPException(
            status_code=502,
            detail="Facilitator returned an invalid XRPL transaction hash",
        )

    if tx_hash != expected_tx_hash:
        raise HTTPException(
            status_code=402,
            detail="Facilitator transaction hash does not match signed X-PAYMENT payload",
        )

    delivered_dec = verify_tx_on_xrpl_ledger(
        tx_hash=tx_hash,
        expected_wallet=expected_wallet,
        expected_symbol=matched_req["assetSymbol"],
        required_amount=Decimal(str(matched_req["maxAmountRequired"])),
        expected_sender=expected_sender,
    )

    return {
        "tx_hash": tx_hash,
        "asset": matched_req["assetSymbol"],
        "amount": format(delivered_dec.normalize(), "f"),
        "network": XRPL_NETWORK_ID,
        "pay_to": expected_wallet,
    }


def sign_spatial_receipt(receipt_body: dict[str, Any]) -> str:
    secret = get_hmac_secret()
    canonical = json.dumps(
        receipt_body,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")

    return hmac.new(
        secret,
        canonical,
        hashlib.sha256,
    ).hexdigest()


def verify_spatial_receipt(
    receipt_body: dict[str, Any],
    supplied_signature: str,
    check_expiry: bool = True,
) -> bool:
    if not supplied_signature or not isinstance(supplied_signature, str):
        return False
    expected_signature = sign_spatial_receipt(receipt_body)
    if not hmac.compare_digest(expected_signature, supplied_signature.strip()):
        return False
    if check_expiry and "lease_expires_at" in receipt_body:
        try:
            expires_at = int(receipt_body["lease_expires_at"])
        except (TypeError, ValueError):
            return False
        if int(time.time()) >= expires_at:
            return False
    return True

