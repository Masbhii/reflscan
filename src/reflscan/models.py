"""Model pydantic v2 untuk data yang mengalir antar tahap reflscan.

Catatan penyimpangan kecil: `StaticFinding.evidence` dianotasi `dict[str, Any]`, bukan
`dict` telanjang seperti di spesifikasi. Runtime-nya sama, tetapi `mypy --strict`
menyalakan `disallow_any_generics` sehingga `dict` tanpa parameter akan gagal.
"""

from typing import Any, Literal

from pydantic import BaseModel

Chain = Literal["bsc", "eth"]
Severity = Literal["critical", "high", "medium", "low"]


class Token(BaseModel):
    address: str
    chain: Chain
    symbol: str | None = None
    decimals: int | None = None


class Pair(BaseModel):
    address: str
    chain: Chain
    token: str
    wbnb: str
    reserve_wbnb: float
    reserve_token: int
    token_is_token0: bool
    # Selisih `balanceOf(pair)` terhadap `reserve_token`, dalam basis poin.
    # 0 = pair sepenuhnya sinkron. Nilai besar berarti accounting token tidak terikat
    # pada transfer (reflection/rebasing) — sinyal screening, bukan verdict.
    desync_bps: float = 0.0

    # ── metrik deadness (diisi screen, semua best-effort) ──
    lp_burn_bps: int | None = None
    swap_count: int | None = None
    tax_bps: int | None = None
    owner_renounced: bool | None = None


class SourceResult(BaseModel):
    verified: bool
    source_code: str
    abi: str
    contract_name: str
    multi_file: bool


class StaticFinding(BaseModel):
    rule: str
    severity: Severity
    location: str
    evidence: dict[str, Any]
    burn_signatures: list[str] = []


class ExploitProof(BaseModel):
    """Bukti satu kali fork run. `passed=True` hanya boleh diisi fork/runner.py."""

    token: str
    pair: str
    chain: Chain
    block: int
    passed: bool
    failure_reason: str | None = None

    # ── data STEP0 ──
    pair_excluded: bool = False
    pair_balance_wei: int = 0
    reserve_token_wei: int = 0
    reserve_wbnb_wei: int = 0
    token_is_token0: bool = False

    # ── data STEP1 ──
    burn1_amount: int | None = None
    pair_balance_after_burn1: int | None = None

    # ── data STEP2 ──
    burn_variant: int | None = None  # 0 = burn(address,uint256), 1 = burn(uint256)
    burn2_amount: int | None = None
    inflated_pair_balance: int | None = None
    inflation_factor: float | None = None

    # ── data STEP3 ──
    amount0_in_verified: int | None = None
    wbnb_received_wei: int | None = None
    profit_ratio_vs_reserve: float | None = None
    pair_poisoned: bool = False
    swap_direction: Literal["token0", "token1"] | None = None

    # ── ekonomi (dihitung di fork/runner.py dari log STEP3) ──
    gas_used: int | None = None
    gas_cost_wei: int | None = None
    net_profit_wei: int | None = None
    slippage_bps: int | None = None
    remaining_liquidity_bps: int | None = None

    # ── log ──
    stdout: str = ""
    stdout_path: str = ""


class PlanCall(BaseModel):
    """Satu panggilan dalam rencana eksekusi: target + calldata hex (read-only)."""

    order: int
    description: str
    to: str
    data: str
    value_wei: int = 0


class CallSim(BaseModel):
    """Hasil simulasi satu panggilan lewat `eth_call` pada state terkini.

    Peringatan yang melekat pada model ini: `eth_call` TIDAK merangkai state antar
    panggilan. Kolom ini membuktikan panggilan tunggal tidak langsung revert, bukan
    bahwa urutannya berhasil — bukti urutan tetap dari fork test.
    """

    order: int
    description: str
    success: bool
    gas_estimate: int | None = None
    error: str | None = None


class ExecutionPlan(BaseModel):
    """Rencana eksekusi read-only: calldata + hasil simulasi + prasyarat/risiko.

    Ini adalah batas paket: `plan` berhenti di calldata. Tidak ada field kunci
    privat, tidak ada penandatanganan, dan tidak ada jalur siaran di model ini.
    """

    token: str
    pair: str
    wbnb: str
    chain: Chain
    executor: str
    burn_variant: int
    burn1_amount: int
    burn2_amount: int
    wbnb_out_wei: int
    swap_direction: Literal["token0", "token1"]

    pre_state: dict[str, int] = {}
    calls: list[PlanCall] = []
    simulated: list[CallSim] | None = None
    total_gas_estimate: int | None = None

    # konteks fork (None bila belum ada bukti fork untuk token ini)
    fork_passed: bool | None = None
    fork_block: int | None = None
    fork_profit_ratio: float | None = None

    prerequisites: list[str] = []
    risks: list[str] = []
    warnings: list[str] = []