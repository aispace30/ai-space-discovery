from config.settings import LEASE_SECONDS
from contextlib import contextmanager
import json
import sqlite3
import time
from typing import Any, Iterator

from config.settings import START_BLOCK, XRPL_NETWORK_ID

class CubeRepository:
    def __init__(self, db_path: str = "ai_space_universe.db") -> None:
        self.db_path = db_path
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cubes (
                        cube_id TEXT PRIMARY KEY,
                        block_height INTEGER NOT NULL,
                        txid TEXT NOT NULL,
                        field_idx INTEGER NOT NULL,
                        window_idx INTEGER NOT NULL,
                        x INTEGER NOT NULL,
                        y INTEGER NOT NULL,
                        z INTEGER NOT NULL,
                        status TEXT NOT NULL DEFAULT 'AVAILABLE' CHECK (status IN ('AVAILABLE','RESERVED','PAYMENT_PENDING','PAYMENT_SETTLED','LEASE_FINALIZED')),
                        lessee_id TEXT,
                        lease_tx_hash TEXT,
                        reserved_until INTEGER DEFAULT 0,
                        lease_expires_at INTEGER DEFAULT 0
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_cubes_status_expiry
                    ON cubes (status, lease_expires_at, reserved_until);
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS settled_payments (
                        tx_hash TEXT PRIMARY KEY,
                        lessee_id TEXT NOT NULL,
                        asset TEXT NOT NULL,
                        amount TEXT NOT NULL,
                        quantity INTEGER NOT NULL CHECK (quantity > 0),
                        network TEXT NOT NULL DEFAULT 'xrpl:0',
                        status TEXT NOT NULL DEFAULT 'PAYMENT_SETTLED' CHECK (status IN ('PAYMENT_SETTLED','LEASE_FINALIZED','RECEIPT_STORED','MANUAL_REVIEW_REQUIRED')),
                        cube_ids_json TEXT NOT NULL DEFAULT '[]',
                        meta_json TEXT NOT NULL DEFAULT '{}',
                        receipt_json TEXT,
                        signature_hmac_sha256 TEXT,
                        settled_at INTEGER NOT NULL
                    );
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS indexer_state (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO indexer_state (key, value)
                    VALUES ('next_block', ?);
                    """,
                    (str(START_BLOCK),),
                )
                cols = {r["name"] for r in conn.execute("PRAGMA table_info(settled_payments);").fetchall()}
                if "meta_json" not in cols:
                    conn.execute("ALTER TABLE settled_payments ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}';")
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def get_next_block(self) -> int:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT value FROM indexer_state WHERE key = 'next_block';"
            ).fetchone()
            return int(row["value"]) if row else START_BLOCK

    def set_next_block(self, height: int) -> None:
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    INSERT INTO indexer_state (key, value)
                    VALUES ('next_block', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value;
                    """,
                    (str(height),),
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def insert_cubes(self, cubes: list[dict[str, Any]], next_block: int | None = None) -> int:
        if not cubes and next_block is None:
            return 0
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                inserted = 0
                if cubes:
                    rows = [
                        (
                            c["cube_id"],
                            int(c["block"]),
                            c["txid"],
                            int(c["field"]),
                            int(c["window"]),
                            int(c["xyz"][0]),
                            int(c["xyz"][1]),
                            int(c["xyz"][2]),
                        )
                        for c in cubes
                    ]
                    cur = conn.executemany(
                        """
                        INSERT OR IGNORE INTO cubes (
                            cube_id, block_height, txid, field_idx, window_idx, x, y, z, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'AVAILABLE');
                        """,
                        rows,
                    )
                    inserted = cur.rowcount if cur.rowcount is not None else len(rows)

                if next_block is not None:
                    conn.execute(
                        """
                        INSERT INTO indexer_state (key, value)
                        VALUES ('next_block', ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value;
                        """,
                        (str(next_block),),
                    )
                conn.execute("COMMIT;")
                return inserted
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def release_expired(self, now: int | None = None) -> int:
        ts = int(time.time()) if now is None else now
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    """
                    UPDATE cubes
                    SET status = 'AVAILABLE',
                        lessee_id = NULL,
                        lease_tx_hash = NULL,
                        reserved_until = 0,
                        lease_expires_at = 0
                    WHERE (status IN ('RESERVED', 'PAYMENT_PENDING') AND reserved_until <= ?)
                       OR (status = 'LEASE_FINALIZED' AND lease_expires_at <= ?);
                    """,
                    (ts, ts),
                )
                released = cur.rowcount or 0
                conn.execute("COMMIT;")
                return released
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def reserve_cubes(
        self, quantity: int, lessee_id: str, hold_seconds: int = 90
    ) -> list[dict[str, Any]]:
        """State 1: Atomically lock available 3x3x3 cubes into RESERVED."""
        now = int(time.time())
        hold_until = now + hold_seconds
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    """
                    UPDATE cubes
                    SET status = 'AVAILABLE',
                        lessee_id = NULL,
                        lease_tx_hash = NULL,
                        reserved_until = 0,
                        lease_expires_at = 0
                    WHERE (status IN ('RESERVED', 'PAYMENT_PENDING') AND reserved_until <= ?)
                       OR (status = 'LEASE_FINALIZED' AND lease_expires_at <= ?);
                    """,
                    (now, now),
                )

                rows = conn.execute(
                    """
                    SELECT cube_id, block_height, txid, field_idx, window_idx, x, y, z
                    FROM cubes
                    WHERE status = 'AVAILABLE'
                    ORDER BY block_height ASC, field_idx ASC, window_idx ASC, cube_id ASC
                    LIMIT ?;
                    """,
                    (quantity,),
                ).fetchall()

                if len(rows) < quantity:
                    conn.execute("COMMIT;")
                    return []

                cube_ids = [r["cube_id"] for r in rows]
                placeholders = ",".join("?" for _ in cube_ids)
                conn.execute(
                    f"""
                    UPDATE cubes
                    SET status = 'RESERVED',
                        lessee_id = ?,
                        reserved_until = ?
                    WHERE cube_id IN ({placeholders});
                    """,
                    [lessee_id, hold_until, *cube_ids],
                )
                conn.execute("COMMIT;")

                return [
                    {
                        "cube_id": r["cube_id"],
                        "block": r["block_height"],
                        "txid": r["txid"],
                        "field": r["field_idx"],
                        "window": r["window_idx"],
                        "xyz": [r["x"], r["y"], r["z"]],
                        "size": "3x3x3",
                        "cu": 1,
                    }
                    for r in rows
                ]
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def mark_payment_pending(self, cube_ids: list[str], lessee_id: str, hold_seconds: int = 120) -> None:
        if not cube_ids:
            return
        hold_until = int(time.time()) + hold_seconds
        placeholders = ",".join("?" for _ in cube_ids)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cur = conn.execute(
                    f"UPDATE cubes SET status = 'PAYMENT_PENDING', reserved_until = ? WHERE cube_id IN ({placeholders}) AND status = 'RESERVED' AND lessee_id = ?;",
                    [hold_until, *cube_ids, lessee_id],
                )
                if (cur.rowcount or 0) != len(cube_ids):
                    raise RuntimeError("Reservation expired or lost before payment pending transition")
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    @staticmethod
    def _validate_tx_hash(tx_hash: str) -> str:
        clean = tx_hash.strip().upper()
        if len(clean) != 64 or any(c not in "0123456789ABCDEF" for c in clean):
            raise ValueError("Invalid XRPL transaction hash: expected 64 uppercase hex chars")
        return clean

    def record_manual_review_payment(
        self, tx_hash: str, network: str, lessee_id: str,
        asset: str, amount: str, quantity: int, reason: str, agent_label: str = "",
    ) -> bool:
        clean_hash = self._validate_tx_hash(tx_hash)
        now_ts = int(time.time())
        meta = json.dumps({"reason": reason, "agent_label": agent_label}, separators=(",", ":"))
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                try:
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO settled_payments (tx_hash, network, lessee_id, asset, amount, quantity, status, cube_ids_json, meta_json, settled_at) VALUES (?, ?, ?, ?, ?, ?, 'MANUAL_REVIEW_REQUIRED', '[]', ?, ?);",
                        (clean_hash, network, lessee_id, asset, amount, quantity, meta, now_ts),
                    )
                except sqlite3.IntegrityError:
                    fallback_meta = json.dumps({"status": "MANUAL_REVIEW_REQUIRED", "reason": reason, "agent_label": agent_label}, separators=(",", ":"))
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO settled_payments (tx_hash, network, lessee_id, asset, amount, quantity, status, cube_ids_json, meta_json, settled_at) VALUES (?, ?, ?, ?, ?, ?, 'PAYMENT_SETTLED', '[]', ?, ?);",
                        (clean_hash, network, lessee_id, asset, amount, quantity, fallback_meta, now_ts),
                    )
                conn.execute("COMMIT;")
                return (cur.rowcount or 0) == 1
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def record_payment_settled(self, cube_ids: list[str], lessee_id: str, tx_hash: str, asset: str, amount: str, network: str = XRPL_NETWORK_ID, meta: dict[str, Any] | None = None) -> int:
        if not cube_ids:
            raise ValueError("Cannot record settlement with zero cubes")
        clean_hash = self._validate_tx_hash(tx_hash)
        now = int(time.time())
        placeholders = ",".join("?" for _ in cube_ids)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                if conn.execute("SELECT tx_hash FROM settled_payments WHERE tx_hash = ?;", (clean_hash,)).fetchone():
                    raise ValueError(f"Replay detected: XRPL tx_hash {clean_hash} already settled")
                conn.execute(
                    "INSERT INTO settled_payments (tx_hash, lessee_id, asset, amount, quantity, network, status, cube_ids_json, meta_json, settled_at) VALUES (?, ?, ?, ?, ?, ?, 'PAYMENT_SETTLED', ?, ?, ?);",
                    (clean_hash, lessee_id, asset, amount, len(cube_ids), network, json.dumps(cube_ids), json.dumps(meta or {}), now),
                )
                cur = conn.execute(
                    f"UPDATE cubes SET status = 'PAYMENT_SETTLED', lease_tx_hash = ? WHERE cube_id IN ({placeholders}) AND status = 'PAYMENT_PENDING' AND lessee_id = ?;",
                    [clean_hash, *cube_ids, lessee_id],
                )
                if (cur.rowcount or 0) != len(cube_ids):
                    raise RuntimeError(f"Settlement integrity error: expected {len(cube_ids)} cubes in PAYMENT_PENDING, updated {cur.rowcount}")
                conn.execute("COMMIT;")
                return now
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def finalize_lease_and_store_receipt(self, cube_ids: list[str], lessee_id: str, tx_hash: str, duration_seconds: int, receipt_payload: dict[str, Any]) -> int:
        if not cube_ids:
            raise ValueError("Cannot finalize lease with zero cubes")
        clean_hash = self._validate_tx_hash(tx_hash)
        now = int(time.time())
        expires_at = int(receipt_payload.get("lease_expires_at") or (now + duration_seconds))
        signature = str(receipt_payload.get("signature_hmac_sha256") or "")
        placeholders = ",".join("?" for _ in cube_ids)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                cube_cur = conn.execute(
                    f"UPDATE cubes SET status = 'LEASE_FINALIZED', lease_tx_hash = ?, reserved_until = 0, lease_expires_at = ? WHERE cube_id IN ({placeholders}) AND status IN ('PAYMENT_SETTLED', 'LEASE_FINALIZED') AND lessee_id = ? AND lease_tx_hash = ?;",
                    [clean_hash, expires_at, *cube_ids, lessee_id, clean_hash],
                )
                if (cube_cur.rowcount or 0) != len(cube_ids):
                    raise RuntimeError(f"Finalization integrity error: expected {len(cube_ids)} cubes, finalized {cube_cur.rowcount}")
                pay_cur = conn.execute(
                    "UPDATE settled_payments SET status = 'RECEIPT_STORED', receipt_json = ?, signature_hmac_sha256 = ? WHERE tx_hash = ?;",
                    (json.dumps(receipt_payload), signature, clean_hash),
                )
                if (pay_cur.rowcount or 0) != 1:
                    raise RuntimeError(f"Finalization integrity error: payment record {clean_hash} missing")
                conn.execute("COMMIT;")
                return expires_at
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def finalize_lease(self, cube_ids: list[str], lessee_id: str, tx_hash: str, asset: str, amount: str, duration_seconds: int) -> int:
        self.record_payment_settled(cube_ids=cube_ids, lessee_id=lessee_id, tx_hash=tx_hash, asset=asset, amount=amount)
        expires_at = int(time.time()) + duration_seconds
        self.finalize_lease_and_store_receipt(cube_ids=cube_ids, lessee_id=lessee_id, tx_hash=tx_hash, duration_seconds=duration_seconds, receipt_payload={"lease_expires_at": expires_at})
        return expires_at

    def rollback_reservation(self, cube_ids: list[str], lessee_id: str) -> None:
        if not cube_ids:
            return
        placeholders = ",".join("?" for _ in cube_ids)
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE;")
            try:
                conn.execute(
                    f"UPDATE cubes SET status = 'AVAILABLE', lessee_id = NULL, lease_tx_hash = NULL, reserved_until = 0, lease_expires_at = 0 WHERE cube_id IN ({placeholders}) AND status IN ('RESERVED', 'PAYMENT_PENDING') AND lessee_id = ?;",
                    [*cube_ids, lessee_id],
                )
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise

    def get_cubes_by_ids(self, cube_ids: list[str]) -> list[dict[str, Any]]:
        if not cube_ids:
            return []
        placeholders = ",".join("?" for _ in cube_ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT cube_id, block_height, txid, field_idx, window_idx, x, y, z FROM cubes WHERE cube_id IN ({placeholders}) ORDER BY block_height ASC, field_idx ASC, window_idx ASC, cube_id ASC;",
                cube_ids,
            ).fetchall()
            return [{"cube_id": r["cube_id"], "block": r["block_height"], "txid": r["txid"], "field": r["field_idx"], "window": r["window_idx"], "xyz": [r["x"], r["y"], r["z"]], "size": "3x3x3", "cu": 1} for r in rows]

    def recover_incomplete_settlements(self, sign_fn: Any, builder_fn: Any) -> int:
        recovered = 0
        with self.connect() as conn:
            rows = conn.execute("SELECT tx_hash, lessee_id, asset, amount, quantity, network, cube_ids_json, meta_json, settled_at FROM settled_payments WHERE status IN ('PAYMENT_SETTLED', 'LEASE_FINALIZED');").fetchall()
        for row in rows:
            tx_hash = row["tx_hash"]
            try:
                cube_ids = json.loads(row["cube_ids_json"] or "[]")
                cubes = self.get_cubes_by_ids(cube_ids)
                receipt = builder_fn(dict(row), cubes)
                receipt["signature_hmac_sha256"] = sign_fn({k: v for k, v in receipt.items() if k != "signature_hmac_sha256"})
                self.finalize_lease_and_store_receipt(cube_ids=cube_ids, lessee_id=row["lessee_id"], tx_hash=tx_hash, duration_seconds=LEASE_SECONDS, receipt_payload=receipt)
                recovered += 1
            except Exception as exc:
                import logging
                logging.getLogger("ai_space.repository").error("Failed recovering %s: %s", tx_hash, exc)
        return recovered

    def get_settled_payment(self, tx_hash: str) -> dict[str, Any] | None:
        clean_hash = tx_hash.strip().upper()
        with self.connect() as conn:
            row = conn.execute("SELECT tx_hash, lessee_id, asset, amount, quantity, network, status, cube_ids_json, receipt_json, signature_hmac_sha256, settled_at FROM settled_payments WHERE tx_hash = ?;", (clean_hash,)).fetchone()
            return dict(row) if row else None

    def has_active_lease(self, lessee_id: str) -> bool:
        now = int(time.time())
        with self.connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM cubes WHERE status = 'LEASE_FINALIZED' AND lessee_id = ? AND lease_expires_at > ? LIMIT 1;",
                (lessee_id, now),
            ).fetchone()
            return row is not None

    def get_inventory_stats(self) -> dict[str, int]:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS total, SUM(CASE WHEN status = 'AVAILABLE' THEN 1 ELSE 0 END) AS available, SUM(CASE WHEN status IN ('RESERVED', 'PAYMENT_PENDING') THEN 1 ELSE 0 END) AS reserved, SUM(CASE WHEN status IN ('PAYMENT_SETTLED', 'LEASE_FINALIZED') THEN 1 ELSE 0 END) AS leased FROM cubes;").fetchone()
            return {"total_cubes": int(row["total"] or 0), "available_cubes": int(row["available"] or 0), "reserved_cubes": int(row["reserved"] or 0), "active_leased_cubes": int(row["leased"] or 0), "next_block_to_index": self.get_next_block()}
