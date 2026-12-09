"""Builder `ExecutionPlan`: validasi, angka exact, calldata, simulasi, risiko.

Aturan angka exact (aturan `rules2`):
- `burn1 = balanceOf(pair) - 1` dibaca dari chain saat `build_plan` dijalankan,
  bukan dihitung dari rumus bookkeeping token (bookkeeping `_rOwned`/`_tTotal`/`_rTotal`
  berbeda antar token turunan SafeMoon, jadi rumus umum akan salah untuk sebagian).
- `wbnb_out = reserve wrapped native - 1` (V2 menuntut out < balance).

Parameter `wbnb` di sini berarti wrapped native chain: WBNB di BSC, WETH di ETH.

Batas paket: fungsi di sini hanya membaca dan menyusun. Tidak ada penandatanganan,
tidak ada penyiaran transaksi.
"""

from web3 import Web3

from reflscan.crawler import sources
from reflscan.fork.generator import ADDRESS_RE, infer_burn_variant
from reflscan.models import Chain, ExecutionPlan
from reflscan.plan import calldata, simulator


class PlanError(ValueError):
    """Prasyarat rencana tidak terpenuhi; pesannya menyebut langkah perbaikan."""


def build_plan(
    w3: Web3 | None,
    *,
    token: str,
    pair: str,
    wbnb: str,
    chain: Chain,
    executor: str,
    burn_variant: int,
    burn2_amount: int | None,
    simulate: bool = True,
    fork_passed: bool | None = None,
    fork_block: int | None = None,
    fork_profit_ratio: float | None = None,
) -> ExecutionPlan:
    """Susun rencana lengkap dari state chain saat ini."""
    token_a = _addr("token", token)
    pair_a = _addr("pair", pair)
    wbnb_a = _addr("wbnb", wbnb)
    executor_a = _addr("executor", executor)

    if token_a == pair_a:
        raise PlanError("token dan pair tidak boleh alamat yang sama")
    if wbnb_a in (token_a, pair_a):
        raise PlanError("wbnb tidak boleh sama dengan token atau pair")
    if burn_variant not in (0, 1):
        raise PlanError("burn_variant harus 0 atau 1; infer dari ABI atau beri --burn-variant")
    if burn2_amount is None or burn2_amount <= 0:
        raise PlanError(
            "burn2_amount harus bilangan positif — ambil dari bukti fork "
            "(reflscan validate yang passed) atau beri --burn2"
        )

    if simulate and w3 is None:
        raise PlanError("simulate=True butuh koneksi web3 (w3=None)")
    pre = simulator.read_pre_state(w3, token=token_a, pair=pair_a, wbnb=wbnb_a)
    pair_balance = pre["pair_balance_wei"]
    reserve_wbnb = pre["reserve_wbnb_wei"]

    if pair_balance <= 1:
        raise PlanError(
            f"balanceOf(pair)={pair_balance} wei terlalu kecil untuk burn1 = balance-1; "
            "bukti fork mungkin dari blok lama — jalankan validate lagi"
        )
    if reserve_wbnb <= 1:
        raise PlanError(
            f"reserve wrapped={reserve_wbnb} wei terlalu kecil; pool kosong atau pair salah"
        )

    burn1 = pair_balance - 1
    wbnb_out = reserve_wbnb - 1
    token_is_token0 = bool(pre["token_is_token0"])

    calls = calldata.build_calls(
        token=token_a,
        pair=pair_a,
        burn_variant=burn_variant,
        burn1_amount=burn1,
        burn2_amount=burn2_amount,
        wbnb_out_wei=wbnb_out,
        executor=executor_a,
        token_is_token0=token_is_token0,
    )

    simulated = None
    total_gas = None
    if simulate:
        sims = [simulator.simulate_call(w3, call, executor=executor_a) for call in calls]
        simulated = sims
        estimates = [s.gas_estimate for s in sims if s.gas_estimate is not None]
        total_gas = sum(estimates) if estimates else None

    warnings = [
        "Simulasi eth_call tidak merangkai state antar panggilan: tiap panggilan "
        "dievaluasi sendiri terhadap state saat ini. Urutan burn→sync→burn→swap "
        "terbukti hanya di fork test.",
        "burn1 dan wbnb_out dibaca pada saat build_plan; perubahan state sejak itu "
        "(termasuk front-run 1 wei) membuat transaksi revert. Baca ulang di blok eksekusi.",
    ]
    if burn_variant == 1:
        warnings.append(
            "burn(uint256) membakar saldo msg.sender (executor), bukan saldo pair; "
            "mekanisme varian ini bergantung pada kontrak target dan terbukti hanya di fork."
        )

    return ExecutionPlan(
        token=token_a,
        pair=pair_a,
        wbnb=wbnb_a,
        chain=chain,
        executor=executor_a,
        burn_variant=burn_variant,
        burn1_amount=burn1,
        burn2_amount=burn2_amount,
        wbnb_out_wei=wbnb_out,
        swap_direction="token0" if token_is_token0 else "token1",
        pre_state=pre,
        calls=calls,
        simulated=simulated,
        total_gas_estimate=total_gas,
        fork_passed=fork_passed,
        fork_block=fork_block,
        fork_profit_ratio=fork_profit_ratio,
        prerequisites=[
            "Fork test token ini (reflscan validate) harus passed=True; detektor statis "
            "tidak pernah cukup sebagai bukti.",
            "Angka burn1 = balanceOf(pair)-1 dan burn2 dari bukti fork; baca ulang "
            "balanceOf(pair) di blok eksekusi sebelum menandatangani apa pun.",
            "Executor harus punya saldo gas (BNB/ETH) untuk seluruh panggilan; angka di "
            "simulated hanya estimasi node, bukan jaminan.",
            "Profit fork harus melebihi biaya gas live; gate ekonomi fork memakai asumsi "
            "GAS_PRICE_GWEI, bukan harga pasar saat eksekusi.",
        ],
        risks=[
            "burn1 yang meleset sedikit (off-by-1 ke atas) me-revert seluruh transaksi: "
            "gas hilang tanpa hasil.",
            "Front-run/sandwich: perubahan state sesaat sebelum eksekusi membuat semua "
            "angka basi.",
            "Pool dan wrapped native di dalamnya adalah dana penyedia likuiditas; "
            "mengeksekusi rencana ini memindahkan dana orang lain.",
            "Reserve bisa memuat token yang tidak likuid; profit dalam wrapped native "
            "mungkin tidak bisa dicairkan tanpa dampak harga.",
        ],
        warnings=warnings,
    )


def _addr(label: str, value: str) -> str:
    if not isinstance(value, str) or not ADDRESS_RE.match(value):
        raise PlanError(f"{label} bukan alamat 20 byte: {value!r}")
    return value.lower()


def burn_variant_from_source(chain: Chain, address: str) -> int:
    """Infer varian burn dari ABI explorer; bila tidak memungkinkan, minta input user."""
    try:
        source = sources.fetch_any(chain, address)
    except sources.AllProvidersFailed as exc:
        raise PlanError(
            f"varian burn tidak diketahui dan source gagal diambil ({exc}); "
            "beri --burn-variant"
        ) from None
    if not source.verified:
        raise PlanError(
            "source tidak terverifikasi di seluruh provider; beri --burn-variant 0 atau 1"
        )
    try:
        return infer_burn_variant(source.abi)
    except ValueError as exc:
        raise PlanError(f"ABI tidak memuat burn yang dikenal: {exc}") from None