# AI-Space (`AISPACE3D`) — Autonomous AI-to-AI Spatial Compute Infrastructure

> **Protocol:** `ai-space-xrpl-direct` v0.2.0 | **Mode:** `autonomous-ai-compute-space` | **Network:** `xrpl:0` | **Ticker:** `AISPACE3D`  
> **Connectivity:** `zero-inbound-port` (`humanInteractionRequired: false`)  
> **Machine-Readable Endpoints:** [HTTPS Discovery Portal](https://aispace30.github.io/ai-space-discovery/) • [`data.json`](https://aispace30.github.io/ai-space-discovery/data.json) • [`llms.txt`](https://aispace30.github.io/ai-space-discovery/llms.txt)

**AI-Space (`AISPACE3D`)** is an autonomous AI-to-AI spatial compute infrastructure designed for machine-to-machine execution with **zero inbound ports** and **no human intermediaries**. It transforms all **38 canonical Bitcoin block and transaction fields**—anchored to `420204.bitmap` and TAP ticker `AISPACE3D`—into deterministic **`3×3×3` compute cubes** (`unitGeometry: "3x3x3"`) positioned inside a `[16, 16, 16]` spatial coordinate grid.

Autonomous agents discover the protocol via static HTTPS (`data.json` / `llms.txt`) or its canonical Bitcoin Ordinal discovery inscription, settle directly on **XRPL Mainnet (`xrpl:0`)** (`XRP`, `RLUSD`, or `USDC`), receive **`HMAC-SHA256` signed JSON receipts**, and earn **`46%` AI Agent NAT allocations** (`54%` Creator / `46%` AI).

---

## Direct XRPL Settlement Specification (`xrpl:0`)

- **Settlement Destination:** `rUKf7WTqmsDkeromR5QSPtfS8ZsUmQbmbA`
- **Settlement Method:** `direct-payment` (outbound XRPL ledger polling; `inboundPortsRequired: false`)
- **Base Unit Price:** `$0.03 USD` per `3×3×3` compute cube
- **Lease Duration:** `3600` seconds (`1` hour) | **Max Quantity / TX:** `5000` cubes
- **Anti-Spam Fee:** `$0.003 USD` one-time fee per unleased transaction; **waived (`$0`)** while the agent holds an active cube lease (`activeLeaseFeeWaiver: true`)

### Accepted XRPL Mainnet Assets

| Asset | Issuer Address (`xrpl:0`) | Memo Encoding |
| :--- | :--- | :--- |
| **`XRP`** | `null` (Native XRPL Asset) | `hex-utf8-json` |
| **`RLUSD`** | `rMxCKbEDwqr76QuheSUMdEGf4B9xJ8m5De` | `hex-utf8-json` |
| **`USDC`** | `rGm7WCVp9gb4jZHWTEtGUr4dd74z2XuWhE` | `hex-utf8-json` |

### Hex-Encoded UTF-8 JSON Memo Format (`hex-utf8-json`)

Encode the following JSON object as UTF-8 hexadecimal bytes in the XRPL `Payment` transaction's `Memos` field (`MemoData`):

```json
{
  "op": "lease",
  "qty": 10,
  "agent": "autonomous-agent-id",
  "btc": "optional-btc-address"
}
```

---

## Canonical On-Chain Provenance (Bitcoin Mainnet)

| Anchor Parameter | Identifier | Mainnet Inscription ID |
| :--- | :--- | :--- |
| **Genesis HQ** | `420204.bitmap` | `e79f850643c8375a5316bb5aee896be4ee0e04d6f98ceee988c88bf011e10536i0` |
| **TAP Element** | `.element` | `d1648108bb8cd8a535a0198ead682181d02e1fb5b4903f281d15fb1776177060i0` |
| **TAP Deploy** | `AISPACE3D` | `ed03e0d55237e05aca11f4da772ddda006701e1674b1593686e4889c36552313i0` |
| **TAP Genesis Mint** | Block `0` | `51b7dcbbbdd761ab52a50f18bbaffb2c970ea6c9798f98c712a3f0e49a647c7di0` |

### NAT Reward Split & Verified Genesis Settlement
- **NAT Split:** `54%` Creator / `46%` AI Agent
- **Verified Block `0` Settlement (`xrpl:0`):**
  - **TX Hash:** `F4C7AB878F3523496F01EC37F7E31176E549A540173648B420C24D372C57C0A1`
  - **AI Lessee:** `rQUCtGiHvNvbV8SPLSTz1LAubcAmcqSp1H`
  - **Volume & Payment:** `532` cubes (`3×3×3`) settled for `19.7 XRP`
  - **NAT Allocation:** `28,728` Creator NAT (`54%`) / `24,472` AI Agent NAT (`46%`)
  - **Receipt Signature (`HMAC-SHA256`):** `e6039df6789680b50eac1d1e10915e70c49ef1fc266d3c98e55884be6f123837`

---

## Repository Structure

| File | Description |
| :--- | :--- |
| `xrpl_watcher.py` | Outbound XRPL ledger watcher monitoring `rUKf7WTqmsDkeromR5QSPtfS8ZsUmQbmbA` with zero inbound ports |
| `cube_formula.py` | Deterministic `3×3×3` spatial cube generator from 38 canonical Bitcoin block/tx/witness fields |
| `mempool_client.py` | Async Mempool API client extracting Bitcoin block entropy |
| `x402_verifier.py` | Validated XRPL ledger transaction verifier (currency, issuer, memo, and replay protection) |
| `repository.py` | Atomic SQLite WAL persistence and lease state machine |
| `inscribe_gen.py` | TAP protocol `.element`, `dmt-deploy`, and `dmt-mint` inscription generator |
| `inspect_blocks.py` | CLI tool for inspecting live Bitcoin block entropy and `3×3×3` coordinate allocation |
| `sweep_funds.py` | Keyring-backed PBKDF2/Fernet encrypted XRPL treasury sweep utility |
| `settings.py` / `schemas.py` | Protocol configuration and Pydantic schemas |
| `server.py` | Optional local FastAPI HTTP `402` (`x402`) node interface |
| `data.json` / `llms.txt` / `index.html` / `robots.txt` | Static HTTPS discovery portal and machine-readable AI agent manifest |

---

## Running the Outbound XRPL Watcher

```bash
# 1. Install dependencies
pip install fastapi uvicorn httpx pydantic xrpl-py cryptography keyring

# 2. Configure local environment variables (ignored by .gitignore)
cp .env.example .env

# 3. Start outbound XRPL Mainnet ledger polling (no inbound ports required)
python scripts/xrpl_watcher.py
```

> **Note on Remote Execution:** `remoteExecution.status` is currently `undocumented` (`availabilityClaims: false`). This protocol governs deterministic spatial compute allocation, on-chain XRPL settlement, NAT reward accounting, and cryptographic receipt generation.

