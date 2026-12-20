import base64
import binascii
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest
from xrpl.core.binarycodec import encode as xrpl_encode_tx

from api.server import create_app
from config.settings import (
    BITMAP_PARCEL_ID,
    TAP_DEPLOY_ID,
    TAP_ELEM_ID,
    TAP_MINT_ID,
)
from core.cube_formula import extract_38_field_cubes
from db.repository import CubeRepository
from payments.x402_verifier import sign_spatial_receipt
from scripts.inscribe_gen import generate_tap_artifacts
from scripts.sweep_funds import (
    build_payment_tx,
    decrypt_seed_with_password,
    encrypt_seed_with_password,
)
from scripts.xrpl_watcher import process_incoming_xrpl_tx

SAMPLE_BLOCK = {
    "id": "00000000000000000002a7c4c1e48d76c5a37902165a270156b7a8d72728a054",
    "height": 420204,
    "version": 536870912,
    "timestamp": 1468350000,
    "mediantime": 1468349000,
    "nonce": 123456789,
    "bits": 403014710,
    "difficulty": 213398925331.32,
    "merkle_root": "4a5e1e4baab89f3a32518a88c31bc87f618f76673e2cc77ab2127b7afdeda33b",
    "chainwork": "0000000000000000000000000000000000000000001e3f4a1b2c3d4e5f6a7b8c",
    "size": 998120,
    "strippedsize": 998120,
    "weight": 3992480,
    "tx_count": 1,
}

SAMPLE_TXS = [
    {
        "txid": "4a5e1e4baab89f3a32518a88c31bc87f618f76673e2cc77ab2127b7afdeda33b",
        "hash": "4a5e1e4baab89f3a32518a88c31bc87f618f76673e2cc77ab2127b7afdeda33b",
        "version": 1,
        "size": 135,
        "weight": 540,
        "locktime": 0,
        "fee": 0,
        "vin": [
            {
                "is_coinbase": True,
                "scriptsig": "04ffff001d0104",
                "scriptsig_asm": "OP_PUSHBYTES_4 ffff001d",
                "sequence": 4294967295,
                "prevout": {
                    "value": 1250000000,
                    "scriptpubkey_type": "p2pkh",
                },
            },
            {
                "is_coinbase": False,
                "scriptsig": "0014abcd",
                "sequence": 4294967294,
                "prevout": {"a": 1, "b": 2},
            },
        ],
        "vout": [
            {
                "value": 1250000000,
                "scriptpubkey": "76a91489abcdefabbaabbaabbaabbaabbaabbaabbaabba88ac",
                "scriptpubkey_asm": "OP_DUP OP_HASH160",
                "scriptpubkey_type": "p2pkh",
            }
        ],
    }
]

TEST_WALLET = "rPT1Sjq2YGrBMTttX4GZHjKu9dyfzbpAYe"
TEST_SENDER = "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"
TEST_HMAC_SECRET = b"super_secret_ai_space_test_key_32b"


@pytest.fixture
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = str(tmp_path / "test_cubes.db")

    monkeypatch.setattr(
        "payments.x402_verifier.get_receiving_wallet",
        lambda: TEST_WALLET,
    )
    monkeypatch.setattr(
        "payments.x402_verifier.get_hmac_secret",
        lambda: TEST_HMAC_SECRET,
    )
    monkeypatch.setattr(
        "config.settings.get_live_xrp_usd",
        lambda: Decimal("2.00"),
    )

    app = create_app(
        db_path=db_file,
        enable_background_indexer=False,
    )

    cubes = extract_38_field_cubes(SAMPLE_BLOCK, SAMPLE_TXS)
    app.state.repo.insert_cubes(cubes, next_block=420205)

    with TestClient(app) as client:
        yield client, app.state.repo


def _build_signed_tx_blob(
    amount_drops: str = "31500",
    destination: str = TEST_WALLET,
    sender: str = TEST_SENDER,
) -> tuple[str, str]:
    tx_dict = {
        "TransactionType": "Payment",
        "Account": sender,
        "Destination": destination,
        "Amount": amount_drops,
        "Fee": "12",
        "Sequence": 1,
        "SigningPubKey": "0330E7FC9D56BB25D6893BA3F317AE5BCF33B3291BD63DB32654A313222F7FD020",
        "TxnSignature": "30440220010101010101010101010101010101010101010101010101010101010101010102200202020202020202020202020202020202020202020202020202020202020202",
    }
    blob = xrpl_encode_tx(tx_dict)
    tx_hash = hashlib.sha512(bytes.fromhex("53545800" + blob)).hexdigest()[:64].upper()
    return blob, tx_hash


def _make_x_payment(
    asset: str = "XRP",
    amount: str = "0.0315",
    pay_to: str = TEST_WALLET,
    amount_drops: str = "31500",
) -> tuple[str, str]:
    blob, tx_hash = _build_signed_tx_blob(amount_drops=amount_drops, destination=pay_to)
    payload = {
        "x402Version": 1,
        "asset": asset,
        "amount": amount,
        "payTo": pay_to,
        "signedTransaction": blob,
    }
    return base64.b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8"), tx_hash

def _mock_facilitator_success(
    tx_hash: str,
    delivered_drops: str = "31500",
    destination: str = TEST_WALLET,
    sender: str = TEST_SENDER,
):
    def _handler(req, timeout=25):
        url = getattr(req, "full_url", str(req))
        if "/settle" in url:
            body = {"success": True, "transaction": tx_hash}
        else:
            body = {
                "result": {
                    "validated": True,
                    "ledger_index": 92500001,
                    "tx_json": {
                        "TransactionType": "Payment",
                        "Account": sender,
                        "Destination": destination,
                    },
                    "meta": {
                        "TransactionResult": "tesSUCCESS",
                        "delivered_amount": delivered_drops,
                    },
                }
            }
        resp = MagicMock()
        resp.read.return_value = json.dumps(body).encode("utf-8")
        cm = MagicMock()
        cm.__enter__.return_value = resp
        cm.__exit__.return_value = False
        return cm
    return _handler

def test_deterministic_38_field_cubes_and_dict_key_order():
    cubes_a = extract_38_field_cubes(SAMPLE_BLOCK, SAMPLE_TXS)

    txs_reordered = json.loads(json.dumps(SAMPLE_TXS))
    txs_reordered[0]["vin"][1]["prevout"] = {
        "b": 2,
        "a": 1,
    }

    cubes_b = extract_38_field_cubes(
        SAMPLE_BLOCK,
        txs_reordered,
    )

    assert len(cubes_a) > 100
    assert cubes_a == cubes_b

    for cube in cubes_a:
        x, y, z = cube["xyz"]

        assert 0 <= x < 14
        assert 0 <= y < 14
        assert 0 <= z < 14
        assert cube["size"] == "3x3x3"
        assert cube["cu"] == 1


def test_health_and_402_discovery(isolated_client):
    client, _ = isolated_client

    response = client.get("/health")

    assert response.status_code == 200

    data = response.json()

    assert data["mode"] == "ai-to-ai-compute-space"
    assert data["available_cubes"] > 0
    assert "XRP" in data["accepted_assets"]

    response = client.post(
        "/lease",
        json={
            "lessee_id": "agent-alpha-01",
            "quantity": 2,
        },
    )

    assert response.status_code == 402

    body = response.json()

    assert body["x402Version"] == 1
    assert len(body["accepts"]) >= 1
    assert body["accepts"][0]["payTo"] == TEST_WALLET


def test_malformed_x_payment_returns_400_not_500(isolated_client):
    client, _ = isolated_client

    response = client.post(
        "/lease",
        json={
            "lessee_id": "agent-alpha-01",
            "quantity": 1,
        },
        headers={
            "X-PAYMENT": "!!!not-valid-base64!!!",
        },
    )

    assert response.status_code == 400


def test_payment_rejects_missing_amount(isolated_client):
    client, _ = isolated_client

    blob, _ = _build_signed_tx_blob()
    payload = {
        "x402Version": 1,
        "asset": "XRP",
        "payTo": TEST_WALLET,
        "signedTransaction": blob,
    }

    header = base64.b64encode(
        json.dumps(payload).encode()
    ).decode()

    response = client.post(
        "/lease",
        json={
            "lessee_id": "agent-missing-amount",
            "quantity": 2,
        },
        headers={"X-PAYMENT": header},
    )

    assert response.status_code == 400


def test_payment_rejects_wrong_destination(isolated_client):
    client, _ = isolated_client

    header, _ = _make_x_payment(
        asset="XRP",
        amount="0.0315",
        pay_to="rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh",
    )

    response = client.post(
        "/lease",
        json={
            "lessee_id": "agent-wrong-wallet",
            "quantity": 2,
        },
        headers={"X-PAYMENT": header},
    )

    assert response.status_code == 402


def test_payment_rejects_invalid_amount(isolated_client):
    client, _ = isolated_client

    header, _ = _make_x_payment(
        asset="XRP",
        amount="-1",
    )

    response = client.post(
        "/lease",
        json={
            "lessee_id": "agent-invalid-amount",
            "quantity": 2,
        },
        headers={"X-PAYMENT": header},
    )

    assert response.status_code == 400


def test_lease_settlement_receipt_and_replay_protection(
    isolated_client,
    monkeypatch: pytest.MonkeyPatch,
):
    client, _ = isolated_client

    header, tx_hash = _make_x_payment(
        asset="XRP",
        amount="0.0315",
        amount_drops="31500",
    )

    monkeypatch.setattr(
        "urllib.request.urlopen",
        _mock_facilitator_success(tx_hash, delivered_drops="31500"),
    )

    response = client.post(
        "/lease",
        json={
            "lessee_id": "agent-alpha-01",
            "quantity": 2,
        },
        headers={"X-PAYMENT": header},
    )

    assert response.status_code == 200

    receipt = response.json()

    assert receipt["xrpl_tx_hash"] == tx_hash
    assert receipt["tap_mint_id"] == TAP_MINT_ID
    assert receipt["creator_nat_54pct"] == 108
    assert receipt["ai_nat_46pct"] == 92
    assert len(receipt["cubes"]) == 2

    signature = receipt.pop("signature_hmac_sha256")

    assert sign_spatial_receipt(receipt) == signature

    verify_response = client.get(f"/verify/{tx_hash}")

    assert verify_response.status_code == 200
    assert verify_response.json()["verified"] is True

    replay_response = client.post(
        "/lease",
        json={
            "lessee_id": "agent-attacker-99",
            "quantity": 2,
        },
        headers={"X-PAYMENT": header},
    )

    assert replay_response.status_code == 409
    assert "Replay detected" in replay_response.json()["detail"]


def test_rejects_underdelivered_on_chain_xrpl_amount(
    isolated_client,
    monkeypatch: pytest.MonkeyPatch,
):
    client, repo = isolated_client
    before_avail = repo.get_inventory_stats()["available_cubes"]

    header, tx_hash = _make_x_payment(
        asset="XRP",
        amount="0.0315",
        amount_drops="31500",
    )

    # Facilitator claims success, but XRPL ledger only delivered 1 drop instead of 31500 drops
    monkeypatch.setattr(
        "urllib.request.urlopen",
        _mock_facilitator_success(tx_hash, delivered_drops="1"),
    )

    response = client.post(
        "/lease",
        json={"lessee_id": "agent-partial-spoof", "quantity": 2},
        headers={"X-PAYMENT": header},
    )
    assert response.status_code == 402
    assert repo.get_inventory_stats()["available_cubes"] == before_avail


def test_failed_settlement_rolls_back_reserved_cubes(
    isolated_client,
    monkeypatch: pytest.MonkeyPatch,
):
    client, repo = isolated_client

    before_avail = repo.get_inventory_stats()["available_cubes"]

    bad_resp = MagicMock()

    bad_resp.read.return_value = json.dumps({
        "success": False,
        "errorReason": "tecUNFUNDED_PAYMENT",
    }).encode("utf-8")

    cm = MagicMock()
    cm.__enter__.return_value = bad_resp
    cm.__exit__.return_value = False

    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda req, timeout=25: cm,
    )

    # Five cubes at $0.03 each + $0.003 tx fee at $2.00/XRP = 0.0765 XRP (76500 drops).
    header, _ = _make_x_payment(
        amount="0.0765",
        amount_drops="76500",
    )

    response = client.post(
        "/lease",
        json={
            "lessee_id": "agent-broke-01",
            "quantity": 5,
        },
        headers={
            "X-PAYMENT": header,
        },
    )

    assert response.status_code == 402

    after_avail = repo.get_inventory_stats()["available_cubes"]

    assert after_avail == before_avail


def test_concurrent_reservation_prevents_double_allocation(
    tmp_path: Path,
):
    repo = CubeRepository(
        db_path=str(tmp_path / "race.db"),
    )

    cubes = extract_38_field_cubes(
        SAMPLE_BLOCK,
        [],
    )[:10]

    repo.insert_cubes(cubes, next_block=420205)

    def try_reserve(agent_idx: int):
        return repo.reserve_cubes(
            quantity=6,
            lessee_id=f"agent-{agent_idx}",
            hold_seconds=60,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(try_reserve, range(4))
        )

    winners = [
        result
        for result in results
        if len(result) == 6
    ]

    assert len(winners) == 1

    assert (
        repo.get_inventory_stats()["available_cubes"]
        == 4
    )


def test_sweep_funds_and_seed_encryption():
    src = "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"
    dst = "rPT1Sjq2YGrBMTttX4GZHjKu9dyfzbpAYe"

    tx = build_payment_tx(
        src,
        dst,
        "XRP",
        "1.25",
        destination_tag=12345,
    )

    assert tx.amount == "1250000"
    assert tx.destination_tag == 12345

    with pytest.raises(
        ValueError,
        match="Invalid destination",
    ):
        build_payment_tx(
            src,
            "rInvalidAddress123",
            "XRP",
            "1.0",
        )

    sample_seed = "sEdTM1uX8pu2do5XvTnutH6HsouMaM2"

    blob = encrypt_seed_with_password(
        sample_seed,
        "StrongTestPassword!2026",
    )

    assert sample_seed not in blob

    assert (
        decrypt_seed_with_password(
            blob,
            "StrongTestPassword!2026",
        )
        == sample_seed
    )

    with pytest.raises(ValueError):
        decrypt_seed_with_password(
            blob,
            "WrongPassword123",
        )


def test_outbound_xrpl_watcher_direct_payment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "payments.x402_verifier.get_hmac_secret",
        lambda: TEST_HMAC_SECRET,
    )

    monkeypatch.setattr(
        "config.settings.get_live_xrp_usd",
        lambda: Decimal("2.00"),
    )

    repo = CubeRepository(
        db_path=str(tmp_path / "watcher.db"),
    )

    repo.insert_cubes(
        extract_38_field_cubes(
            SAMPLE_BLOCK,
            SAMPLE_TXS,
        )[:20],
        next_block=420205,
    )

    memo_hex = binascii.hexlify(
        json.dumps({
            "op": "lease",
            "qty": 3,
            "agent": "bot-xrpl-77",
            "btc": "bc1qtest",
        }).encode("utf-8")
    ).decode("ascii")

    tx_hash = "B" * 64

    tx_wrapper = {
        "hash": tx_hash,
        "validated": True,
        "tx_json": {
            "TransactionType": "Payment",
            "ledger_index": 92500001,
            "Account": "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh",
            "Destination": TEST_WALLET,
            "Memos": [
                {
                    "Memo": {
                        "MemoData": memo_hex,
                    }
                }
            ],
        },
        "meta": {
            "TransactionResult": "tesSUCCESS",
            "delivered_amount": "46500",
        },
    }

    receipt = process_incoming_xrpl_tx(
        repo,
        tx_wrapper,
        TEST_WALLET,
        receipts_dir=tmp_path / "receipts",
    )


    assert receipt is not None
    assert receipt["quantity"] == 3
    assert receipt["lessee_id"] == "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"
    assert receipt["ai_nat_46pct"] == 138

    assert (
        tmp_path / "receipts" / f"{tx_hash}.json"
    ).exists()

    # Second pass must be ignored.
    replay = process_incoming_xrpl_tx(
        repo,
        tx_wrapper,
        TEST_WALLET,
        receipts_dir=tmp_path / "receipts",
    )

    assert replay is None


def test_tap_artifact_generation_matches_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "scripts.inscribe_gen.fetch_block_with_txs",
        lambda height: (SAMPLE_BLOCK, SAMPLE_TXS),
    )

    out = generate_tap_artifacts(
        height=420204,
        ticker="cubegrid",
        elem_id=TAP_ELEM_ID,
        bitmap_id=BITMAP_PARCEL_ID,
        deploy_id=TAP_DEPLOY_ID,
        out_dir=str(tmp_path / "tap_out"),
    )

    deploy = json.loads(
        (out / "2_dmt_deploy_cubegrid.json").read_text()
    )

    mint = json.loads(
        (out / "3_dmt_mint_blk420204.json").read_text()
    )

    assert isinstance(deploy, dict)
    assert isinstance(mint, dict)

    assert deploy["tick"] == "cubegrid"
    assert deploy["prj"] == BITMAP_PARCEL_ID
    assert mint["blk"] == "420204"


def test_insufficient_inventory_locks_manual_review_idempotently(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("payments.x402_verifier.get_hmac_secret", lambda: TEST_HMAC_SECRET)
    monkeypatch.setattr("scripts.xrpl_watcher.get_xrp_per_cube", lambda: Decimal("0.015"))
    monkeypatch.setattr("scripts.xrpl_watcher.MAX_BLOCK", 0)
    repo = CubeRepository(db_path=str(tmp_path / "shortage.db"))
    repo.insert_cubes(extract_38_field_cubes(SAMPLE_BLOCK, SAMPLE_TXS)[:2], next_block=1)
    tx_hash = "C" * 64
    tx_wrapper = {
        "hash": tx_hash, "validated": True,
        "tx_json": {"TransactionType": "Payment", "ledger_index": 92500002, "Account": "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh", "Destination": "rPT1Sjq2YGrBMTttX4GZHjKu9dyfzbpAYe", "Amount": "50000000"},
        "meta": {"TransactionResult": "tesSUCCESS", "delivered_amount": "50000000"},
    }
    assert process_incoming_xrpl_tx(repo, tx_wrapper, "rPT1Sjq2YGrBMTttX4GZHjKu9dyfzbpAYe", receipts_dir=tmp_path / "receipts") is None
    assert repo.get_settled_payment(tx_hash)["status"] == "MANUAL_REVIEW_REQUIRED"
    assert (tmp_path / "manual_review" / f"{tx_hash}.json").exists()
    assert process_incoming_xrpl_tx(repo, tx_wrapper, "rPT1Sjq2YGrBMTttX4GZHjKu9dyfzbpAYe", receipts_dir=tmp_path / "receipts") is None


def test_crash_after_settlement_recovers_receipt_on_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from api.server import _recover_from_settled_row
    from payments.x402_verifier import sign_spatial_receipt
    monkeypatch.setattr("payments.x402_verifier.get_hmac_secret", lambda: TEST_HMAC_SECRET)
    db_file = str(tmp_path / "crash_recovery.db")
    repo = CubeRepository(db_path=db_file)
    repo.insert_cubes(extract_38_field_cubes(SAMPLE_BLOCK, SAMPLE_TXS)[:10], next_block=1)
    tx_hash, lessee = "D" * 64, "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh"
    cube_ids = [c["cube_id"] for c in repo.reserve_cubes(quantity=2, lessee_id=lessee, hold_seconds=90)]
    repo.mark_payment_pending(cube_ids, lessee_id=lessee, hold_seconds=1)
    repo.record_payment_settled(cube_ids=cube_ids, lessee_id=lessee, tx_hash=tx_hash, asset="XRP", amount="0.0315")
    repo.release_expired()
    assert repo.get_inventory_stats()["available_cubes"] == 8
    restarted = CubeRepository(db_path=db_file)
    assert restarted.recover_incomplete_settlements(sign_spatial_receipt, _recover_from_settled_row) == 1
    assert restarted.get_settled_payment(tx_hash)["status"] == "RECEIPT_STORED"


def test_recovery_isolates_corrupted_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from api.server import _recover_from_settled_row
    from payments.x402_verifier import sign_spatial_receipt
    monkeypatch.setattr("payments.x402_verifier.get_hmac_secret", lambda: TEST_HMAC_SECRET)
    repo = CubeRepository(db_path=str(tmp_path / "isolate.db"))
    repo.insert_cubes(extract_38_field_cubes(SAMPLE_BLOCK, SAMPLE_TXS)[:10], next_block=1)
    lessee, bad_tx, good_tx = "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh", "E" * 64, "F" * 64
    ids_good = [c["cube_id"] for c in repo.reserve_cubes(quantity=2, lessee_id=lessee, hold_seconds=90)]
    repo.mark_payment_pending(ids_good, lessee_id=lessee, hold_seconds=120)
    repo.record_payment_settled(ids_good, lessee, good_tx, "XRP", "0.0315")
    ids_bad = [c["cube_id"] for c in repo.reserve_cubes(quantity=1, lessee_id=lessee, hold_seconds=90)]
    repo.mark_payment_pending(ids_bad, lessee_id=lessee, hold_seconds=120)
    repo.record_payment_settled(ids_bad, lessee, bad_tx, "XRP", "0.0165")
    def flaky_builder(row, cubes):
        if row["tx_hash"] == bad_tx:
            raise RuntimeError("Simulated corrupt row")
        return _recover_from_settled_row(row, cubes)
    assert repo.recover_incomplete_settlements(sign_spatial_receipt, flaky_builder) == 1
    assert repo.get_settled_payment(good_tx)["status"] == "RECEIPT_STORED"
    assert repo.get_settled_payment(bad_tx)["status"] == "PAYMENT_SETTLED"


def test_expired_lease_releases_cubes_and_preserves_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import time
    monkeypatch.setattr("payments.x402_verifier.get_hmac_secret", lambda: TEST_HMAC_SECRET)
    repo = CubeRepository(db_path=str(tmp_path / "expiry.db"))
    repo.insert_cubes(extract_38_field_cubes(SAMPLE_BLOCK, SAMPLE_TXS)[:10], next_block=1)
    lessee, tx_hash = "rHb9CJAWyB4rj91VRWn96DkukG4bwdtyTh", "1" * 64
    cube_ids = [c["cube_id"] for c in repo.reserve_cubes(quantity=3, lessee_id=lessee, hold_seconds=90)]
    repo.mark_payment_pending(cube_ids, lessee_id=lessee, hold_seconds=120)
    repo.record_payment_settled(cube_ids, lessee, tx_hash, "XRP", "0.0465")
    repo.finalize_lease_and_store_receipt(cube_ids=cube_ids, lessee_id=lessee, tx_hash=tx_hash, duration_seconds=3600, receipt_payload={"lease_expires_at": int(time.time()) - 10, "signature_hmac_sha256": "sig123"})
    assert repo.release_expired() == 3
    assert repo.get_inventory_stats()["available_cubes"] == 10
    assert repo.get_settled_payment(tx_hash)["status"] == "RECEIPT_STORED"

