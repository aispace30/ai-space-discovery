import json
import time
from typing import Any
import urllib.error
import urllib.parse
import urllib.request

from config.settings import MEMPOOL_API


def _validate_https_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"Insecure or invalid URL rejected: {url}")


def http_get_text(url: str, timeout: int = 25, retries: int = 3) -> str:
    _validate_https_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": "ai-space-indexer/0.2"})
    last_err: Exception | None = None

    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8").strip()
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError as exc:
            last_err = exc
            if attempt < retries - 1:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise

    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def http_get_json(url: str, timeout: int = 25, retries: int = 3) -> Any:
    return json.loads(http_get_text(url, timeout=timeout, retries=retries))


def fetch_block_with_txs(
    height: int, base_api: str = MEMPOOL_API
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Fetch a Bitcoin block header and all of its paginated transactions."""
    if not isinstance(height, int) or height < 0:
        raise ValueError("Block height must be a non-negative integer")

    bhash = http_get_text(f"{base_api}/block-height/{height}")
    blk = http_get_json(f"{base_api}/block/{bhash}")
    tx_count = int(blk.get("tx_count", 1))

    txs: list[dict[str, Any]] = []
    for start_idx in range(0, tx_count, 25):
        ep = (
            f"{base_api}/block/{bhash}/txs"
            if start_idx == 0
            else f"{base_api}/block/{bhash}/txs/{start_idx}"
        )
        page = http_get_json(ep)
        if isinstance(page, list):
            txs.extend(page)

    return blk, txs
