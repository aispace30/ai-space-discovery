import urllib.request
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("ai-space-3d")
BASE = "https://raw.githubusercontent.com/aispace30/ai-space-discovery/main"

@mcp.tool()
def get_compute_spec() -> str:
    """Fetch live AI-Space-3D (AISPACE3D) 3x3x3 DMT spatial compute pricing & XRPL rules."""
    with urllib.request.urlopen(f"{BASE}/data.json", timeout=10) as resp:
        return resp.read().decode("utf-8")

@mcp.tool()
def fetch_lease_receipt(tx_hash: str) -> str:
    """Retrieve the HMAC-SHA256 signed receipt and 3x3x3 xyz coordinates for an XRPL payment."""
    clean_hash = tx_hash.strip().upper()
    with urllib.request.urlopen(f"{BASE}/receipts/{clean_hash}.json", timeout=10) as resp:
        return resp.read().decode("utf-8")

if __name__ == "__main__":
    mcp.run()
