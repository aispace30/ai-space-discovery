import json
from pathlib import Path
import sys

from clients.mempool_client import fetch_block_with_txs
from config.settings import (
    AI_SPACE_ELEMENT_FIELD,
    AI_SPACE_ELEMENT_PATTERN,
    AI_SPACE_TICKER,
    BITMAP_PARCEL_ID,
    SPATIAL_BOUNDS,
    TAP_DEPLOY_ID,
    TAP_ELEM_ID,
)
from core.cube_formula import extract_38_field_cubes

def generate_tap_artifacts(
    height: int = 420204,
    ticker: str = AI_SPACE_TICKER,
    elem_id: str = TAP_ELEM_ID,
    bitmap_id: str = BITMAP_PARCEL_ID,
    deploy_id: str = TAP_DEPLOY_ID,
    out_dir: str = "tap_out",
) -> Path:
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    blk, txs = fetch_block_with_txs(height)
    cubes = extract_38_field_cubes(blk, txs, bounds=SPATIAL_BOUNDS)

    element_spec = {
        "p": "tap",
        "op": "dmt-element",
        "name": ticker,
        "pat": AI_SPACE_ELEMENT_PATTERN,
        "fld": AI_SPACE_ELEMENT_FIELD,
    }
    deploy_spec = {
        "p": "tap",
        "op": "dmt-deploy",
        "elem": elem_id,
        "tick": ticker,
        "prj": bitmap_id,
        "dim": "a",
        "dt": "h",
    }
    mint_spec = {
        "p": "tap",
        "op": "dmt-mint",
        "dep": deploy_id,
        "tick": ticker,
        "blk": str(height),
    }
    preview_report = {
        "block": height,
        "ticker": ticker,
        "total_3x3x3_cubes": len(cubes),
        "sample_coordinates": [c["xyz"] for c in cubes[:16]],
    }

    (target_dir / f"1_dmt_element_{ticker}.json").write_text(
        json.dumps(element_spec, separators=(",", ":"))
    )
    (target_dir / f"2_dmt_deploy_{ticker}.json").write_text(
        json.dumps(deploy_spec, separators=(",", ":"))
    )
    (target_dir / f"3_dmt_mint_blk{height}.json").write_text(
        json.dumps(mint_spec, separators=(",", ":"))
    )
    (target_dir / f"preview_blk{height}.json").write_text(
        json.dumps(preview_report, indent=2)
    )
    return target_dir

def main() -> None:
    height = int(sys.argv[1]) if len(sys.argv) > 1 else 420204
    out = generate_tap_artifacts(height=height)
    print(f"Generated TAP artifacts + preview for block #{height} in ./{out}/")

if __name__ == "__main__":
    main()

