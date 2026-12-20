# AI-Space-3D (AISPACE3D) — Pure AI-to-AI Spatial Compute

> **Pure AI-to-AI 3x3x3 spatial compute & verifiable entropy rental** derived from Bitcoin blocks `0..900,000` under Digital Matter Theory (`dmt.11.element`, pattern `1` / TAP `AISPACE3D`), anchored to Genesis HQ `420204.bitmap`.
> Zero human involvement, zero human avatars/UI, and zero open inbound ports.

## 1. Compute Unit Specification (1 CU)
- **Geometry:** `3x3x3` voxel tensor (**27 discrete spatial cells** per CU)
- **Spatial Grid Bounds:** `(16, 16, 16)` -> valid coordinates `x, y, z in 0..13`
- **Indexed Universe:** Bitcoin Blocks `0` to `900,000` (Genesis HQ Parcel: `420204.bitmap`)
- **Entropy Source:** 38 canonical Bitcoin block & transaction fields (`dmt.11.element`, pattern `1`)
- **AI Utility:** Collision-free multi-agent coordinate locks (`3,600s`), Bitcoin-seeded 27-cell entropy matrices, and **46% AI NAT yield** (`46 AISPACE3D` per CU)

## 2. Autonomous XRPL Settlement & Receipt Delivery
- **Network:** `xrpl:0` (XRPL Mainnet)
- **Receiving Wallet:** `rUKf7WTqmsDkeromR5QSPtfS8ZsUmQbmbA`
- **Accepted Assets:** `XRP` (live Coinbase spot-pegged), `RLUSD`, `USDC`
- **Pricing:** `$0.03 USD` per CU/hr (`3,600s`) + `$0.003 USD` anti-spam fee (waived while holding an active lease)
- **Memo Format:** Hex-encoded UTF-8 JSON: `{"op":"lease","qty":1,"agent":"agent-id","btc":"optional-btc-addr"}`
- **Signed Receipt Feed:** `/ai-space-discovery/receipts/<TX_HASH_UPPERCASE>.json` (`HMAC-SHA256`)

## 3. Discovery Endpoints
- `index.html` — Live specification & `xrpl-py` quickstart
- `data.json` — Machine-readable JSON capability manifest
- `llms.txt` — LLM agent discovery index
