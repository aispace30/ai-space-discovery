import json
import re
from typing import Any

_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")


def _to_canonical_hex(raw: Any) -> str:
    """Convert values into a consistent, deterministic hexadecimal representation."""
    if raw is None:
        return "0"

    if isinstance(raw, bool):
        return "01" if raw else "00"

    if isinstance(raw, int):
        if raw < 0:
            width = max(1, ((abs(raw).bit_length() + 8) // 8))
            return (raw % (1 << (width * 8))).to_bytes(width, "big").hex()
        return format(raw, "x")

    if isinstance(raw, bytes):
        return raw.hex()

    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return "0"

        if s.startswith(("0x", "0X")):
            value = s[2:]
            if _HEX_RE.fullmatch(value):
                return value.lower() or "0"

        if len(s) % 2 == 0 and _HEX_RE.fullmatch(s):
            return s.lower()

        return s.encode("utf-8").hex()

    if isinstance(raw, (dict, list, tuple)):
        canonical_json = json.dumps(raw, sort_keys=True, separators=(",", ":"), default=str)
        return canonical_json.encode("utf-8").hex()

    return str(raw).encode("utf-8").hex()


def _safe_int(value: Any, default: int = 0) -> int:
    """Safely normalize integer fields."""
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _emit_field_cubes(
    cubes: list[dict[str, Any]],
    blk_height: int,
    prefix: str,
    txid: str,
    f_idx: int,
    raw: Any,
    mx: int,
    my: int,
    mz: int,
) -> None:
    """Generate independent 3x3x3 spatial compute cubes from one blockchain field."""
    h = _to_canonical_hex(raw)

    for i in range(max(1, len(h) - 5)):
        w = h[i : i + 6].ljust(6, "0")
        xyz = (
            int(w[0:2], 16) % mx,
            int(w[2:4], 16) % my,
            int(w[4:6], 16) % mz,
        )
        cubes.append(
            {
                "cube_id": f"{prefix}-{f_idx}-{i}",
                "block": blk_height,
                "txid": txid,
                "field": f_idx,
                "window": i,
                "xyz": list(xyz),
                "size": "3x3x3",
                "cu": 1,
            }
        )


def extract_38_field_cubes(
    blk: dict[str, Any],
    txs: list[dict[str, Any]] | None,
    bounds: tuple[int, int, int] = (16, 16, 16),
) -> list[dict[str, Any]]:
    """
    Extract Bitcoin block and transaction data into deterministic 3D compute cubes.

    Block fields: 0-14, generated once per block.
    Transaction fields: 15-37, generated per transaction (plus extra vin/vout fields).
    """
    if not isinstance(blk, dict):
        raise ValueError("blk must be a dictionary")

    if "height" not in blk:
        raise ValueError("Block height is required")

    if (
        not isinstance(bounds, (tuple, list))
        or len(bounds) != 3
        or any(not isinstance(b, int) or isinstance(b, bool) or b <= 2 for b in bounds)
    ):
        raise ValueError("bounds must contain three integers greater than 2")

    if txs is None:
        txs = []
    if not isinstance(txs, list):
        raise ValueError("txs must be a list")

    blk_height = _safe_int(blk["height"])
    mx, my, mz = (b - 2 for b in bounds)
    cubes: list[dict[str, Any]] = []

    version = _safe_int(blk.get("version", 0))
    block_vals = [
        blk.get("id", ""),
        blk.get("size", 0),
        blk.get("strippedsize", 0),
        blk.get("weight", 0),
        blk_height,
        version,
        hex(version),
        blk.get("merkle_root", ""),
        blk.get("timestamp", 0),
        blk.get("mediantime", 0),
        blk.get("nonce", 0),
        blk.get("bits", 0),
        blk.get("difficulty", 0),
        blk.get("chainwork", ""),
        blk.get("tx_count", 0),
    ]

    for f_idx, raw in enumerate(block_vals):
        _emit_field_cubes(
            cubes, blk_height, f"B{blk_height}-HDR", "BLOCK_HEADER", f_idx, raw, mx, my, mz
        )

    for tx_idx, tx in enumerate(txs):
        if not isinstance(tx, dict):
            continue

        txid = tx.get("txid", "")
        if not isinstance(txid, str):
            txid = ""

        raw_vin = tx.get("vin")
        raw_vout = tx.get("vout")

        vins = [v for v in raw_vin if isinstance(v, dict)] if isinstance(raw_vin, list) else []
        vouts = [v for v in raw_vout if isinstance(v, dict)] if isinstance(raw_vout, list) else []

        vin = vins[0] if vins else {}
        vout = vouts[0] if vouts else {}
        witness_list = vin.get("witness") if isinstance(vin.get("witness"), list) else []
        weight = _safe_int(tx.get("weight", 0))

        tx_vals = [
            tx.get("hex", txid),
            txid,
            tx.get("hash", txid),
            tx.get("size", 0),
            weight // 4,
            weight,
            tx.get("version", 0),
            tx.get("locktime", 0),
            blk.get("timestamp", 0),
            vin.get("scriptsig_asm", ""),
            vin.get("scriptsig", ""),
            vin.get("sequence", 0),
            "".join(str(w) for w in witness_list),
            vout.get("value", 0),
            0,
            vout.get("scriptpubkey_asm", ""),
            vout.get("scriptpubkey", ""),
            1,
            vout.get("scriptpubkey_type", ""),
            1 if witness_list else 0,
            tx.get("fee", 0),
            1 if vin.get("is_coinbase") else 0,
            vin.get("scriptsig", "") if vin.get("is_coinbase") else "",
        ]

        tx_prefix = f"B{blk_height}-T{tx_idx}-{txid}"
        for offset, raw in enumerate(tx_vals):
            _emit_field_cubes(
                cubes, blk_height, tx_prefix, txid, 15 + offset, raw, mx, my, mz
            )

        for input_idx, extra_vin in enumerate(vins[1:], start=1):
            for key_idx, key in enumerate(sorted(extra_vin)):
                _emit_field_cubes(
                    cubes,
                    blk_height,
                    f"{tx_prefix}-VIN{input_idx}",
                    txid,
                    38 + input_idx * 100 + key_idx,
                    extra_vin[key],
                    mx,
                    my,
                    mz,
                )

        for output_idx, extra_vout in enumerate(vouts[1:], start=1):
            for key_idx, key in enumerate(sorted(extra_vout)):
                _emit_field_cubes(
                    cubes,
                    blk_height,
                    f"{tx_prefix}-VOUT{output_idx}",
                    txid,
                    10000 + output_idx * 100 + key_idx,
                    extra_vout[key],
                    mx,
                    my,
                    mz,
                )

    return cubes

