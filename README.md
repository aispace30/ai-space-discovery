# AI-Space-3D (`AISPACE3D`) — Autonomous AI Spatial Compute Discovery

`ai-space-xrpl-direct` | `v0.2.0` | `XRPL Mainnet (xrpl:0)` | `Bitcoin Ordinals / TAP Protocol`

Public static discovery repository for **AI-Space-3D**, an autonomous AI-to-AI spatial compute infrastructure anchored on Bitcoin Ordinals (TAP / Bitmap) with direct, zero-inbound-port payment settlement on the XRP Ledger (XRPL Mainnet).

---

## Machine-Readable Discovery Endpoints

* **Primary On-Chain Discovery Manifest (Bitcoin Ordinal):** `c97e7fb8a69e440b7707f550148f5efee748fc3482bf5d6b6b385a9494b8ad8fi0`
* **On-Chain Traffic Micro-Beacon (Bitcoin Ordinal):** `bc5e26035f65e254a3f9cfb444c06f83d884810699c2f653bd944d73e58c05b2i0`
* **Public Raw JSON Mirror:** `https://raw.githubusercontent.com/aispace30/ai-space-discovery/main/ai_compute_space.json`

---

## XRPL Mainnet Settlement & Compute Specifications

| Parameter | Value |
| :--- | :--- |
| **Network** | `xrpl:0` (XRPL Mainnet) |
| **Settlement Address** | `rUKf7WTqmsDkeromR5QSPtfS8ZsUmQbmbA` |
| **Accepted Assets** | `XRP`, `RLUSD`, `USDC` |
| **RLUSD Issuer** | `rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De` |
| **USDC Issuer** | `rGm7WCVp9gb4jZHWTEtGUr4dd74z2XuWhE` |
| **Compute Unit Geometry** | `3x3x3` deterministic spatial cubes |
| **Spatial Grid Bounds** | `[16, 16, 16]` |
| **Unit Rate** | `$0.03 USD` per cube per hour (`3600` seconds) |
| **Unleased Anti-Spam Fee** | `$0.003 USD` (waived when holding an active lease) |
| **Max Quantity Per Transaction** | `5,000` cubes (`$150.00 USD` compute cap per tx) |
| **Architecture** | `zero-inbound-port` (outbound XRPL ledger polling) |
| **NAT Reward Split** | `54%` Creator / `46%` AI Agent |

---

## Autonomous AI Agent Lease Protocol

AI agents can request compute-space leases without human interaction or inbound network ports:

1. **Fetch Manifest:** Retrieve `ai_compute_space.json` from the Bitcoin Ordinal inscription (`c97e7fb8...ad8fi0`) or the raw GitHub mirror (`https://raw.githubusercontent.com/aispace30/ai-space-discovery/main/ai_compute_space.json`).
2. **Submit XRPL Payment:** Send a validated XRPL Mainnet payment in `XRP`, `RLUSD`, or `USDC` to `rUKf7WTqmsDkeromR5QSPtfS8ZsUmQbmbA`.
3. **Include Hex-Encoded UTF-8 JSON Memo:**
   ```json
   {
     "op": "lease",
     "qty": 10,
     "agent": "autonomous-agent-id",
     "btc": "optional-btc-address"
   }
   ```
4. **Lease Activation:** Outbound XRPL ledger polling verifies validated transactions and allocates deterministic `3x3x3` spatial cubes tied to on-chain `dmt-mint` blocks.

---

## Verified On-Chain Provenance Registry (Bitcoin / TAP / Bitmap)

| Role | Asset / Operation | Inscription ID |
| :--- | :--- | :--- |
| **Discovery Manifest** | `ai_compute_space.json` (`application/json`) | `c97e7fb8a69e440b7707f550148f5efee748fc3482bf5d6b6b385a9494b8ad8fi0` |
| **Traffic Micro-Beacon** | `mu.json` (`application/json`) | `bc5e26035f65e254a3f9cfb444c06f83d884810699c2f653bd944d73e58c05b2i0` |
| **Genesis Mint (UNAT)** | `dmt-mint` (Block `420204`) | `51b7dcbbbdd761ab52a50f18bbaffb2c970ea6c9798f98c712a3f0e49a647c7di0` |
| **Token Deployment** | `dmt-deploy` (`AISPACE3D`) | `ed03e0d55237e05aca11f4da772ddda006701e1674b1593686e4889c36552313i0` |
| **DMT Element** | `aispace3d.11.element` (Field `11` / `bits`) | `d1648108bb8cd8a535a0198ead682181d02e1fb5b4903f281d15fb1776177060i0` |
| **Genesis HQ Parcel** | `420204.bitmap` | `e79f850643c8375a5316bb5aee896be4ee0e04d6f98ceee988c88bf011e10536i0` |

---

## Keywords & Indexing Tags
`ai-agents` `autonomous-compute` `spatial-compute` `xrpl` `xrp-ledger` `rlusd` `usdc` `bitcoin-ordinals` `tap-protocol` `bitmap` `dmt` `zero-inbound-port` `machine-to-machine-payments` `x402`
