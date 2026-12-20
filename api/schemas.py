from typing import Any
from pydantic import BaseModel, Field

from config.settings import MAX_LEASE_QTY

class LeaseRequest(BaseModel):
    lessee_id: str = Field(
        ...,
        min_length=3,
        max_length=128,
        pattern=r"^[a-zA-Z0-9._:-]+$",
        description="Autonomous AI agent identifier or XRPL address",
    )
    quantity: int = Field(
        default=1,
        ge=1,
        le=MAX_LEASE_QTY,
        description="Number of 3x3x3 spatial compute units (CUs) to rent",
    )
    ai_btc: str = Field(
        default="UNSPECIFIED_BTC_ADDR",
        max_length=128,
        description="Optional Bitcoin address for bonus TAP/NAT allocation",
    )

class AllocatedCube(BaseModel):
    cube_id: str
    block: int
    txid: str
    field: int
    window: int
    xyz: list[int]
    size: str = "3x3x3"
    cu: int = 1

class LeaseReceipt(BaseModel):
    protocol: str = "ai-space-x402"
    version: str = "0.2.0"
    mode: str = "autonomous-ai-compute-space"
    ticker: str
    bitmap_parcel_id: str
    tap_elem_id: str
    tap_deploy_id: str
    tap_mint_id: str
    lessee_id: str
    ai_btc: str
    quantity: int
    unit_geometry: str = "3x3x3"
    spatial_bounds: list[int]
    lease_expires_at: int
    xrpl_tx_hash: str
    settled_asset: str
    settled_amount: str
    creator_nat_54pct: int
    ai_nat_46pct: int
    cubes: list[AllocatedCube]
    signature_hmac_sha256: str

class HealthResponse(BaseModel):
    status: str
    mode: str = "ai-to-ai-compute-space"
    network: str
    ticker: str
    total_cubes: int
    available_cubes: int
    active_leased_cubes: int
    next_block_to_index: int
    accepted_assets: list[str]
    x402_requirements_preview: list[dict[str, Any]]

