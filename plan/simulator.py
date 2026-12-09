"""Simulasi read-only: baca state pair dan uji tiap panggilan dengan `eth_call`.

Semua akses chain di sini bersifat baca (`eth_call`, `estimate_gas`, kontrak view).
Tidak ada `send_transaction` dan tidak ada `send_raw_transaction` di modul ini.

Batas penting yang harus dipegang pemanggil: `eth_call` mengevaluasi SATU panggilan
terhadap SATU state. Ia tidak merangkai state antar panggilan, jadi urutan
burn -> sync -> burn -> swap terbukti hanya di fork test (fork/runner.py).
"""

from web3 import Web3

from reflscan.liquidity import pancakeswap
from reflscan.models import CallSim, PlanCall


def read_pre_state(w3: Web3, *, token: str, pair: str, wbnb: str) -> dict[str, int]:
    """State pair terkini yang menjadi dasar semua angka rencana (dalam wei)."""
    reserves = pancakeswap.get_reserves(w3, pair)
    on_token0 = pancakeswap.token_is_token0(w3, pair, token)
    return {
        "pair_balance_wei": pancakeswap.pair_token_balance(w3, token, pair),
        "reserve_token_wei": reserves[0] if on_token0 else reserves[1],
        "reserve_wbnb_wei": reserves[1] if on_token0 else reserves[0],
        "token_is_token0": 1 if on_token0 else 0,
    }


def simulate_call(w3: Web3, call: PlanCall, *, executor: str) -> CallSim:
    """Uji satu panggilan dengan `eth_call`, lalu `estimate_gas` bila lolos.

    Revert dilaporkan sebagai `success=False` dengan pesan exception-nya — bukan
    dielempar, supaya satu panggilan yang gagal tidak menyembunyikan hasil lain.
    """
    tx = {
        "from": executor,
        "to": call.to,
        "data": call.data,
        "value": call.value_wei,
    }
    try:
        w3.eth.call(tx)
    except Exception as exc:  # node menolak: revert, out of gas, dsb.
        return CallSim(
            order=call.order,
            description=call.description,
            success=False,
            error=f"{type(exc).__name__}: {exc}",
        )
    try:
        gas = int(w3.eth.estimate_gas(tx))
    except Exception as exc:
        # call sah tapi estimasi node gagal (mis. node membatasi estimateGas):
        # tetap success, tanpa angka gas.
        return CallSim(
            order=call.order,
            description=call.description,
            success=True,
            error=f"estimate_gas gagal: {type(exc).__name__}: {exc}",
        )
    return CallSim(
        order=call.order, description=call.description, success=True, gas_estimate=gas
    )