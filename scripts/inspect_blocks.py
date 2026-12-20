import sys

from clients.mempool_client import fetch_block_with_txs
from config.settings import GENESIS_BITMAP, SPATIAL_BOUNDS, USD_PER_CUBE
from core.cube_formula import extract_38_field_cubes


def inspect_block(height: int) -> None:
    print(f"\nFetching Bitcoin block #{height}...")
    blk, txs = fetch_block_with_txs(height)
    cubes = extract_38_field_cubes(blk, txs, bounds=SPATIAL_BOUNDS)

    hdr_cubes = sum(1 for c in cubes if c["txid"] == "BLOCK_HEADER")
    tx_cubes = len(cubes) - hdr_cubes
    est_hourly_usd = len(cubes) * USD_PER_CUBE

    print(f"Block Hash     : {blk.get('id')}")
    print(f"Transactions   : {len(txs)} (reported tx_count: {blk.get('tx_count')})")
    print(f"Header Cubes   : {hdr_cubes:,} (3x3x3 CU)")
    print(f"Tx Cubes       : {tx_cubes:,} (3x3x3 CU)")
    print(f"Total Capacity : {len(cubes):,} x 3x3x3 Compute Units")
    print(f"Hourly Yield   : ${est_hourly_usd:,.2f} USD @ ${USD_PER_CUBE}/CU")


def main() -> None:
    heights = [int(arg) for arg in sys.argv[1:]] if len(sys.argv) > 1 else [GENESIS_BITMAP]
    for h in heights:
        inspect_block(h)


if __name__ == "__main__":
    main()


