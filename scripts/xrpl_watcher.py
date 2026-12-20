import asyncio
import binascii
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
import subprocess
from typing import Any

from xrpl.asyncio.clients import AsyncJsonRpcClient
from xrpl.core.addresscodec import is_valid_classic_address
from xrpl.models.requests import AccountTx
from xrpl.utils import drops_to_xrp

from api.server import MIN_BUFFER_CUBES, index_single_block
from config.settings import (
    AI_SPACE_TICKER,
    BASE_TX_FEE_USD,
    BITMAP_PARCEL_ID,
    DEFAULT_DB_PATH,
    LEASE_SECONDS,
    MAX_BLOCK,
    MAX_LEASE_QTY,
    SPATIAL_BOUNDS,
    TAP_DEPLOY_ID,
    TAP_ELEM_ID,
    TAP_MINT_ID,
    XRPL_NETWORK_ID,
    XRPL_RPC,
    get_enabled_assets,
    get_receiving_wallet,
    get_xrp_per_cube,
    get_xrp_tx_fee,
)
from db.repository import CubeRepository
from payments.x402_verifier import sign_spatial_receipt

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("ai_space.xrpl_watcher")

POLL_INTERVAL_SECONDS = 8
RECEIPTS_DIR = Path("receipts")


def _is_valid_tx_hash(tx_hash: str) -> bool:
    return len(tx_hash) == 64 and all(c in "0123456789ABCDEF" for c in tx_hash)


def _publish_receipt_to_github(out_file: Path, tx_hash: str) -> None:
    """Optionally push signed JSON receipt to GitHub for zero-inbound-port agent retrieval."""
    if os.getenv("AI_SPACE_AUTO_PUSH_RECEIPTS", "0").strip() != "1":
        return
    try:
        subprocess.run(["git", "add", "-f", str(out_file)], check=True, capture_output=True, text=True)
        subprocess.run(
            ["git", "commit", "-m", f"Publish signed lease receipt {tx_hash[:12]}"],
            check=True,
            capture_output=True,
            text=True,
        )
        subprocess.run(["git", "push", "origin", "main"], check=True, capture_output=True, text=True)
        logger.info("Published receipt %s to GitHub discovery mirror", tx_hash)
    except Exception as exc:
        logger.warning("Local receipt saved for %s, but GitHub push skipped/failed: %s", tx_hash, exc)


def _write_receipt_file_safe(receipt: dict[str, Any], tx_hash: str, receipts_dir: Path) -> None:
    try:
        receipts_dir.mkdir(parents=True, exist_ok=True)
        out_file = receipts_dir / f"{tx_hash}.json"
        out_file.write_text(json.dumps(receipt, indent=2))
        if receipts_dir == RECEIPTS_DIR:
            _publish_receipt_to_github(out_file, tx_hash)
    except OSError as exc:
        logger.warning("Database lease finalized for %s, but receipt file write failed: %s", tx_hash, exc)

def _decode_memo_payload(tx_json: dict[str, Any]) -> dict[str, Any]:
    memos = tx_json.get("Memos")
    if not isinstance(memos, list):
        return {}
    for item in memos:
        memo_obj = item.get("Memo") if isinstance(item, dict) else None
        if not isinstance(memo_obj, dict):
            continue
        raw_hex = memo_obj.get("MemoData")
        if not isinstance(raw_hex, str) or not raw_hex:
            continue
        try:
            decoded = binascii.unhexlify(raw_hex).decode("utf-8")
            parsed = json.loads(decoded)
            if isinstance(parsed, dict):
                return parsed
        except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
            continue
    return {}


def _parse_delivered_amount(
    meta: dict[str, Any], tx_json: dict[str, Any], wallet_addr: str
) -> tuple[str, Decimal] | None:
    if tx_json.get("TransactionType") != "Payment":
        return None
    if tx_json.get("Destination") != wallet_addr:
        return None
    if meta.get("TransactionResult") != "tesSUCCESS":
        return None

    delivered = meta.get("delivered_amount")
    if delivered is None:
        return None

    enabled = get_enabled_assets()

    if isinstance(delivered, str):
        if "XRP" not in enabled or not delivered.isdigit():
            return None
        return "XRP", Decimal(str(drops_to_xrp(delivered)))

    if isinstance(delivered, dict):
        currency = str(delivered.get("currency", ""))
        issuer = str(delivered.get("issuer", ""))
        value_str = str(delivered.get("value", "0"))
        for sym, cfg in enabled.items():
            if cfg.issuer and cfg.currency == currency and cfg.issuer == issuer:
                return sym, Decimal(value_str)

    return None


def _build_watcher_receipt(
    lessee_id: str,
    payer_xrpl: str,
    ai_btc: str,
    quantity: int,
    expires_at: int,
    tx_hash: str,
    asset_sym: str,
    amount_str: str,
    network: str,
    cubes: list[dict[str, Any]],
) -> dict[str, Any]:
    nat_total = len(cubes) * 100
    creator_54 = int(nat_total * 0.54)
    ai_46 = nat_total - creator_54

    receipt: dict[str, Any] = {
        "protocol": "ai-space-xrpl-direct",
        "version": "0.2.0",
        "mode": "autonomous-ai-compute-space",
        "network": network,
        "ticker": AI_SPACE_TICKER,
        "bitmap_parcel_id": BITMAP_PARCEL_ID,
        "tap_elem_id": TAP_ELEM_ID,
        "tap_deploy_id": TAP_DEPLOY_ID,
        "tap_mint_id": TAP_MINT_ID,
        "lessee_id": lessee_id,
        "payer_xrpl": payer_xrpl,
        "ai_btc": ai_btc,
        "quantity": quantity,
        "unit_geometry": "3x3x3",
        "spatial_bounds": list(SPATIAL_BOUNDS),
        "lease_expires_at": expires_at,
        "xrpl_tx_hash": tx_hash,
        "settled_asset": asset_sym,
        "settled_amount": amount_str,
        "creator_nat_54pct": creator_54,
        "ai_nat_46pct": ai_46,
        "cubes": cubes,
    }
    receipt["signature_hmac_sha256"] = sign_spatial_receipt(receipt)
    return receipt


def process_incoming_xrpl_tx(
    repo: CubeRepository,
    tx_wrapper: dict[str, Any],
    wallet_addr: str,
    receipts_dir: Path = RECEIPTS_DIR,
) -> dict[str, Any] | None:
    if tx_wrapper.get("validated") is not True:
        return None

    tx_json = tx_wrapper.get("tx_json") or tx_wrapper.get("tx") or {}
    meta = tx_wrapper.get("meta") or {}

    ledger_index = tx_wrapper.get("ledger_index") or tx_json.get("ledger_index")
    if isinstance(ledger_index, bool) or not isinstance(ledger_index, int) or ledger_index < 1:
        return None

    tx_hash = str(tx_wrapper.get("hash") or tx_json.get("hash") or "").strip().upper()
    if not _is_valid_tx_hash(tx_hash):
        return None

    sender_addr = str(tx_json.get("Account") or "").strip()
    if not is_valid_classic_address(sender_addr) or sender_addr == wallet_addr:
        return None

    if repo.get_settled_payment(tx_hash) is not None:
        return None

    parsed_amt = _parse_delivered_amount(meta, tx_json, wallet_addr)
    if parsed_amt is None:
        return None

    asset_sym, paid_amount = parsed_amt
    if paid_amount <= Decimal("0"):
        return None

    memo = _decode_memo_payload(tx_json)
    agent_label = str(memo.get("agent") or "")[:128]
    lessee_id = sender_addr
    waive_tx_fee = repo.has_active_lease(sender_addr)

    if asset_sym == "XRP":
        unit_price = get_xrp_per_cube()
        tx_fee = Decimal("0") if waive_tx_fee else get_xrp_tx_fee()
    else:
        unit_price = get_enabled_assets()[asset_sym].unit_price_per_cube
        tx_fee = Decimal("0") if waive_tx_fee else BASE_TX_FEE_USD

    if unit_price <= Decimal("0") or paid_amount <= tx_fee:
        logger.info("Ignoring tx %s below anti-spam fee (%s %s)", tx_hash, paid_amount, asset_sym)
        return None

    max_affordable_cubes = int((paid_amount - tx_fee) // unit_price)
    if max_affordable_cubes < 1:
        logger.info("Ignoring underpaid tx %s (%s %s)", tx_hash, paid_amount, asset_sym)
        return None

    requested_qty = memo.get("qty")
    if isinstance(requested_qty, int) and not isinstance(requested_qty, bool) and 1 <= requested_qty <= max_affordable_cubes:
        quantity = min(requested_qty, MAX_LEASE_QTY)
    else:
        quantity = min(max_affordable_cubes, MAX_LEASE_QTY)
    ai_btc = str(memo.get("btc") or "UNSPECIFIED_BTC_ADDR")[:128]
    amount_str = format(paid_amount.normalize(), "f")

    try:
        reserved = repo.reserve_cubes(quantity=quantity, lessee_id=lessee_id, hold_seconds=90)
    except ValueError:
        reserved = []
    if len(reserved) < quantity:
        if reserved:
            repo.rollback_reservation([c["cube_id"] for c in reserved], lessee_id)
        blocks_indexed_now = 0
        while repo.get_inventory_stats()["available_cubes"] < quantity and blocks_indexed_now < 5:
            next_blk = repo.get_inventory_stats()["next_block_to_index"]
            if next_blk > MAX_BLOCK:
                break
            try:
                index_single_block(repo, next_blk)
                blocks_indexed_now += 1
            except Exception as idx_exc:
                logger.warning("On-demand indexing failed at block %s: %s", next_blk, idx_exc)
                break
        try:
            reserved = repo.reserve_cubes(quantity=quantity, lessee_id=lessee_id, hold_seconds=90)
        except ValueError:
            reserved = []

    if len(reserved) < quantity:
        if reserved:
            repo.rollback_reservation([c["cube_id"] for c in reserved], lessee_id)
        recorded = repo.record_manual_review_payment(
            tx_hash=tx_hash,
            network=XRPL_NETWORK_ID,
            lessee_id=lessee_id,
            asset=asset_sym,
            amount=amount_str,
            quantity=quantity,
            reason="INSUFFICIENT_CUBE_INVENTORY",
            agent_label=agent_label,
        )
        if recorded:
            review_dir = receipts_dir.parent / "manual_review"
            review_dir.mkdir(parents=True, exist_ok=True)
            (review_dir / f"{tx_hash}.json").write_text(json.dumps({
                "status": "MANUAL_REVIEW_REQUIRED",
                "reason": "INSUFFICIENT_CUBE_INVENTORY",
                "tx_hash": tx_hash,
                "payer_xrpl": sender_addr,
                "agent_label": agent_label,
                "asset": asset_sym,
                "paid_amount": amount_str,
                "requested_quantity": quantity,
            }, indent=2))
            logger.error("Locked paid tx %s as MANUAL_REVIEW_REQUIRED in DB (%s %s for %s cubes)", tx_hash, amount_str, asset_sym, quantity)
        return None

    reserved_ids = [c["cube_id"] for c in reserved]
    settled = False
    try:
        repo.mark_payment_pending(reserved_ids, lessee_id, hold_seconds=120)
        settled_at = repo.record_payment_settled(
            cube_ids=reserved_ids,
            lessee_id=lessee_id,
            tx_hash=tx_hash,
            asset=asset_sym,
            amount=amount_str,
            network=XRPL_NETWORK_ID,
            meta={"payer_xrpl": sender_addr, "ai_btc": ai_btc},
        )
        settled = True
        expires_at = settled_at + LEASE_SECONDS

        receipt = _build_watcher_receipt(
            lessee_id=lessee_id,
            payer_xrpl=sender_addr,
            ai_btc=ai_btc,
            quantity=quantity,
            expires_at=expires_at,
            tx_hash=tx_hash,
            asset_sym=asset_sym,
            amount_str=amount_str,
            network=XRPL_NETWORK_ID,
            cubes=reserved,
        )
        repo.finalize_lease_and_store_receipt(
            cube_ids=reserved_ids,
            lessee_id=lessee_id,
            tx_hash=tx_hash,
            duration_seconds=LEASE_SECONDS,
            receipt_payload=receipt,
        )
    except Exception:
        if not settled:
            repo.rollback_reservation(reserved_ids, lessee_id)
        raise

    _write_receipt_file_safe(receipt, tx_hash, receipts_dir)
    logger.info("Leased %s x 3x3x3 cubes to %s via XRPL tx %s", quantity, lessee_id, tx_hash)
    return receipt


def _recover_watcher_row(row: dict[str, Any], cubes: list[dict[str, Any]]) -> dict[str, Any]:
    meta = json.loads(row.get("meta_json") or "{}")
    payer_xrpl = str(meta.get("payer_xrpl") or row["lessee_id"])
    ai_btc = str(meta.get("ai_btc") or "UNSPECIFIED_BTC_ADDR")
    expires_at = int(row["settled_at"]) + LEASE_SECONDS
    receipt = _build_watcher_receipt(
        lessee_id=row["lessee_id"],
        payer_xrpl=payer_xrpl,
        ai_btc=ai_btc,
        quantity=int(row["quantity"]),
        expires_at=expires_at,
        tx_hash=row["tx_hash"],
        asset_sym=row["asset"],
        amount_str=row["amount"],
        network=row.get("network") or XRPL_NETWORK_ID,
        cubes=cubes,
    )
    _write_receipt_file_safe(receipt, row["tx_hash"], RECEIPTS_DIR)
    return receipt


async def run_outbound_watcher(db_path: str = DEFAULT_DB_PATH) -> None:
    repo = CubeRepository(db_path=db_path)
    recovered = repo.recover_incomplete_settlements(sign_spatial_receipt, _recover_watcher_row)
    if recovered:
        logger.info("Recovered %s incomplete XRPL settlement(s) on startup", recovered)

    wallet_addr = get_receiving_wallet()
    client = AsyncJsonRpcClient(XRPL_RPC)
    seen_tx_hashes: set[str] = set()

    logger.info("AI-Space Outbound XRPL Watcher started (Zero Inbound Ports)")
    logger.info("Monitoring XRPL receiving address: %s", wallet_addr)

    while True:
        try:
            repo.release_expired()
            stats = repo.get_inventory_stats()
            if stats["available_cubes"] < MIN_BUFFER_CUBES and stats["next_block_to_index"] <= MAX_BLOCK:
                target_blk = stats["next_block_to_index"]
                inserted = await asyncio.to_thread(index_single_block, repo, target_blk)
                logger.info("Indexed Bitcoin block #%s (+%s cubes)", target_blk, inserted)

            resp = await client.request(
                AccountTx(account=wallet_addr, ledger_index_min=-1, ledger_index_max=-1, limit=25)
            )
            txs = resp.result.get("transactions", [])
            for tx_item in reversed(txs):
                if tx_item.get("validated") is True:
                    tx_json = tx_item.get("tx_json") or tx_item.get("tx") or {}
                    tx_hash = str(tx_item.get("hash") or tx_json.get("hash") or "").strip().upper()
                    if tx_hash and tx_hash in seen_tx_hashes:
                        continue
                    process_incoming_xrpl_tx(repo, tx_item, wallet_addr)
                    if tx_hash:
                        seen_tx_hashes.add(tx_hash)
        except Exception as exc:
            logger.warning("Watcher poll cycle warning: %s", exc)

        await asyncio.sleep(POLL_INTERVAL_SECONDS)


def main() -> None:
    try:
        asyncio.run(run_outbound_watcher())
    except KeyboardInterrupt:
        logger.info("AI-Space Outbound XRPL Watcher stopped cleanly.")


if __name__ == "__main__":
    main()


