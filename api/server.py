import asyncio
from contextlib import asynccontextmanager
import hmac
import json
import logging
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from api.schemas import HealthResponse, LeaseReceipt, LeaseRequest
from clients.mempool_client import fetch_block_with_txs
from config.settings import (
    AI_SPACE_TICKER,
    BITMAP_PARCEL_ID,
    DEFAULT_DB_PATH,
    LEASE_SECONDS,
    MAX_BLOCK,
    SPATIAL_BOUNDS,
    TAP_DEPLOY_ID,
    TAP_ELEM_ID,
    TAP_MINT_ID,
    XRPL_NETWORK_ID,
    get_enabled_assets,
)
from core.cube_formula import extract_38_field_cubes
from db.repository import CubeRepository
from payments.x402_verifier import (
    build_payment_requirements,
    settle_x402_payment,
    sign_spatial_receipt,
)

logger = logging.getLogger("ai_space.server")

MIN_BUFFER_CUBES = 2500
INDEXER_POLL_SECONDS = 10


def _is_valid_xrpl_tx_hash(tx_hash: str) -> bool:
    clean = tx_hash.strip().upper()
    return len(clean) == 64 and all(c in "0123456789ABCDEF" for c in clean)


def _build_receipt_payload(
    lessee_id: str,
    ai_btc: str,
    quantity: int,
    expires_at: int,
    tx_hash: str,
    asset: str,
    amount: str,
    cubes: list[dict[str, Any]],
) -> dict[str, Any]:
    nat_total = len(cubes) * 100
    creator_54 = int(nat_total * 0.54)
    ai_46 = nat_total - creator_54

    payload: dict[str, Any] = {
        "protocol": "ai-space-x402",
        "version": "0.2.0",
        "mode": "autonomous-ai-compute-space",
        "ticker": AI_SPACE_TICKER,
        "bitmap_parcel_id": BITMAP_PARCEL_ID,
        "tap_elem_id": TAP_ELEM_ID,
        "tap_deploy_id": TAP_DEPLOY_ID,
        "tap_mint_id": TAP_MINT_ID,
        "lessee_id": lessee_id,
        "ai_btc": ai_btc,
        "quantity": quantity,
        "unit_geometry": "3x3x3",
        "spatial_bounds": list(SPATIAL_BOUNDS),
        "lease_expires_at": expires_at,
        "xrpl_tx_hash": tx_hash,
        "settled_asset": asset,
        "settled_amount": amount,
        "creator_nat_54pct": creator_54,
        "ai_nat_46pct": ai_46,
        "cubes": cubes,
    }
    payload["signature_hmac_sha256"] = sign_spatial_receipt(payload)
    return payload


def _recover_from_settled_row(row: dict[str, Any], cubes: list[dict[str, Any]]) -> dict[str, Any]:
    meta = json.loads(row.get("meta_json") or "{}")
    ai_btc = str(meta.get("ai_btc") or "UNSPECIFIED_BTC_ADDR")
    expires_at = int(row["settled_at"]) + LEASE_SECONDS
    return _build_receipt_payload(
        lessee_id=row["lessee_id"],
        ai_btc=ai_btc,
        quantity=int(row["quantity"]),
        expires_at=expires_at,
        tx_hash=row["tx_hash"],
        asset=row["asset"],
        amount=row["amount"],
        cubes=cubes,
    )


def index_single_block(repo: CubeRepository, height: int) -> int:
    blk, txs = fetch_block_with_txs(height)
    cubes = extract_38_field_cubes(blk, txs, bounds=SPATIAL_BOUNDS)
    return repo.insert_cubes(cubes, next_block=height + 1)


async def _background_indexer(app: FastAPI) -> None:
    repo: CubeRepository = app.state.repo
    while not app.state.stop_event.is_set():
        try:
            await asyncio.to_thread(
                repo.recover_incomplete_settlements,
                sign_spatial_receipt,
                _recover_from_settled_row,
            )
            await asyncio.to_thread(repo.release_expired)
            stats = await asyncio.to_thread(repo.get_inventory_stats)
            next_blk = stats["next_block_to_index"]

            if stats["available_cubes"] < MIN_BUFFER_CUBES and next_blk <= MAX_BLOCK:
                inserted = await asyncio.to_thread(index_single_block, repo, next_blk)
                logger.info("Indexed block %s (+%s cubes)", next_blk, inserted)
                continue
        except Exception as exc:
            logger.warning("Background indexer cycle error: %s", exc)

        try:
            await asyncio.wait_for(app.state.stop_event.wait(), timeout=INDEXER_POLL_SECONDS)
        except asyncio.TimeoutError:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    db_path = getattr(app.state, "db_path", DEFAULT_DB_PATH)
    if not getattr(app.state, "repo", None):
        app.state.repo = CubeRepository(db_path=db_path)
    app.state.repo.recover_incomplete_settlements(
        sign_spatial_receipt, _recover_from_settled_row
    )
    app.state.stop_event = asyncio.Event()
    enable_bg = getattr(app.state, "enable_background_indexer", True)
    task = asyncio.create_task(_background_indexer(app)) if enable_bg else None
    try:
        yield
    finally:
        app.state.stop_event.set()
        if task:
            await task


def create_app(
    db_path: str = DEFAULT_DB_PATH, enable_background_indexer: bool = True
) -> FastAPI:
    app = FastAPI(
        title="AI-Space Bitmap Compute Rental API",
        version="0.2.0",
        description="Autonomous AI-to-AI 3x3x3 Bitmap Compute Space Rental settled on XRPL via x402",
        lifespan=lifespan,
    )
    app.state.db_path = db_path
    app.state.enable_background_indexer = enable_background_indexer
    app.state.repo = CubeRepository(db_path=db_path)

    @app.get("/health", response_model=HealthResponse)
    def health(request: Request) -> HealthResponse:
        repo: CubeRepository = request.app.state.repo
        repo.release_expired()
        stats = repo.get_inventory_stats()
        enabled_symbols = list(get_enabled_assets().keys())
        resource_url = str(request.base_url).rstrip("/") + "/lease"
        preview = build_payment_requirements(quantity=1, resource_url=resource_url)

        return HealthResponse(
            status="ok",
            network=XRPL_NETWORK_ID,
            ticker=AI_SPACE_TICKER,
            total_cubes=stats["total_cubes"],
            available_cubes=stats["available_cubes"],
            active_leased_cubes=stats["active_leased_cubes"],
            next_block_to_index=stats["next_block_to_index"],
            accepted_assets=enabled_symbols,
            x402_requirements_preview=preview,
        )

    @app.get("/verify/{tx_hash}")
    def verify_settlement(tx_hash: str, request: Request) -> dict[str, Any]:
        clean_hash = tx_hash.strip().upper()
        if not _is_valid_xrpl_tx_hash(clean_hash):
            raise HTTPException(status_code=400, detail="Invalid XRPL transaction hash format")

        repo: CubeRepository = request.app.state.repo
        record = repo.get_settled_payment(clean_hash)
        if not record:
            raise HTTPException(status_code=404, detail="Transaction hash not found in settled leases")

        if record["status"] in ("PAYMENT_SETTLED", "LEASE_FINALIZED") or not record.get("receipt_json"):
            repo.recover_incomplete_settlements(
                sign_spatial_receipt, _recover_from_settled_row
            )
            record = repo.get_settled_payment(clean_hash)
            assert record is not None

        if record["network"] != XRPL_NETWORK_ID:
            raise HTTPException(status_code=409, detail="Settlement network mismatch")

        if record["status"] != "RECEIPT_STORED":
            raise HTTPException(status_code=409, detail=f"Incomplete settlement state: {record['status']}")

        try:
            stored_receipt = json.loads(record["receipt_json"])
            stored_sig = str(stored_receipt.get("signature_hmac_sha256") or "")
            unsigned_body = {
                k: v for k, v in stored_receipt.items() if k != "signature_hmac_sha256"
            }
            expected_sig = sign_spatial_receipt(unsigned_body)
            sig_valid = bool(stored_sig) and hmac.compare_digest(stored_sig, expected_sig)
        except Exception as exc:
            raise HTTPException(status_code=500, detail="Corrupted stored receipt payload") from exc

        if not sig_valid:
            raise HTTPException(status_code=409, detail="Receipt HMAC signature verification failed")

        return {
            "verified": True,
            "network": record["network"],
            "settlement_status": record["status"],
            "hmac_verified": True,
            "tx_hash": record["tx_hash"],
            "lessee_id": record["lessee_id"],
            "asset": record["asset"],
            "amount": record["amount"],
            "quantity": record["quantity"],
            "settled_at": record["settled_at"],
            "receipt": stored_receipt,
        }

    @app.post("/lease", response_model=LeaseReceipt)
    def lease_compute_space(
        body: LeaseRequest,
        request: Request,
        x_payment: str | None = Header(default=None, alias="X-PAYMENT"),
    ) -> Any:
        repo: CubeRepository = request.app.state.repo
        resource_url = str(request.url)
        has_lease = repo.has_active_lease(body.lessee_id)
        include_tx_fee = not has_lease

        if not x_payment:
            reqs = build_payment_requirements(
                quantity=body.quantity,
                resource_url=resource_url,
                include_tx_fee=include_tx_fee,
            )
            return JSONResponse(
                status_code=402,
                content={
                    "x402Version": 1,
                    "error": "X-PAYMENT header required for autonomous AI compute lease",
                    "accepts": reqs,
                },
            )

        reserved = repo.reserve_cubes(
            quantity=body.quantity, lessee_id=body.lessee_id, hold_seconds=90
        )
        if len(reserved) < body.quantity:
            raise HTTPException(
                status_code=409,
                detail=f"Insufficient 3x3x3 compute cubes currently available for {body.quantity} CU",
            )

        reserved_ids = [c["cube_id"] for c in reserved]
        payment_settled = False

        try:
            repo.mark_payment_pending(reserved_ids, body.lessee_id, hold_seconds=120)
            settlement = settle_x402_payment(
                payment_header=x_payment,
                quantity=body.quantity,
                resource_url=resource_url,
                include_tx_fee=include_tx_fee,
            )

            settled_at = repo.record_payment_settled(
                cube_ids=reserved_ids,
                lessee_id=body.lessee_id,
                tx_hash=settlement["tx_hash"],
                asset=settlement["asset"],
                amount=settlement["amount"],
                network=settlement["network"],
                meta={"ai_btc": body.ai_btc},
            )
            payment_settled = True

            expires_at = settled_at + LEASE_SECONDS
            receipt_payload = _build_receipt_payload(
                lessee_id=body.lessee_id,
                ai_btc=body.ai_btc,
                quantity=body.quantity,
                expires_at=expires_at,
                tx_hash=settlement["tx_hash"],
                asset=settlement["asset"],
                amount=settlement["amount"],
                cubes=reserved,
            )

            repo.finalize_lease_and_store_receipt(
                cube_ids=reserved_ids,
                lessee_id=body.lessee_id,
                tx_hash=settlement["tx_hash"],
                duration_seconds=LEASE_SECONDS,
                receipt_payload=receipt_payload,
            )
            return receipt_payload

        except ValueError as replay_err:
            if not payment_settled:
                repo.rollback_reservation(reserved_ids, body.lessee_id)
            raise HTTPException(status_code=409, detail=str(replay_err)) from replay_err
        except Exception:
            if not payment_settled:
                repo.rollback_reservation(reserved_ids, body.lessee_id)
            raise

    return app


app = create_app()

