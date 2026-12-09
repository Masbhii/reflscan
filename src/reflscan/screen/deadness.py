"""Metrik "token mati" yang dipakai tahap screen.

Semua angka dihitung dari chain, bukan dari klaim agregator:

- `swap_count`  : jumlah log `Swap` pada pair dalam `window` blok terakhir.
- `tax_bps`     : `_taxFee`/`taxFee`/`_buyTax`+`_sellTax` bila ada getter, jika tidak
                  dari source lewat `TAX_RE` (best-effort).
- `lp_burn_bps` : saham LP yang dipegang `0x…dEaD`, `0x0`, atau pair itu sendiri.
- `owner_state` : `renounced` bila `owner()` nol, `dev_holding_bps` dari saldo owner.

`is_dead` sengaja longgar: likuiditas sudah disaring pemanggil, jadi di sini hanya
menolak pool yang terlalu hidup atau tanpa sinyal keamanan sama sekali.
"""

import re
from typing import Any

from web3 import Web3

from reflscan.liquidity import pancakeswap

SWAP_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"
DEAD = ("0x000000000000000000000000000000000000dead", "0x" + "00" * 20)
TAX_RE = re.compile(r"_(?:taxFee|buyTax|sellTax)\s*=\s*(\d+)")
BPS = 10_000

OWNER_ABI = [
    {
        "inputs": [],
        "name": "owner",
        "outputs": [{"internalType": "address", "name": "", "type": "address"}],
        "stateMutability": "view",
        "type": "function",
    }
]
TAX_GETTERS = ("_taxFee", "taxFee", "_buyTax", "buyTax", "_sellTax", "sellTax")


def swap_count(w3: Web3, pair: str, head: int, window: int) -> int:
    """Jumlah `Swap` dalam `window` blok; rentang dipersempit bila RPC menolak."""
    span = window
    while span >= 50:
        try:
            logs = w3.eth.get_logs(
                {
                    "address": pancakeswap.checksum(pair),
                    "fromBlock": max(0, head - span),
                    "toBlock": head,
                    "topics": [SWAP_TOPIC],
                }
            )
            return len(logs)
        except Exception:
            span //= 4
    return 0


def lp_burn_bps(w3: Web3, pair: str) -> int:
    """Basis poin supply LP yang berada di alamat mati atau di pair itu sendiri."""
    contract = w3.eth.contract(
        address=pancakeswap.checksum(pair), abi=pancakeswap.ERC20_ABI
    )
    try:
        supply = int(contract.functions.totalSupply().call())
    except Exception:
        return 0
    if supply == 0:
        return 0
    burned = 0
    for holder in (*DEAD, pair):
        try:
            burned += int(
                contract.functions.balanceOf(pancakeswap.checksum(holder)).call()
            )
        except Exception:
            continue
    return min(BPS, burned * BPS // supply)


def tax_bps(w3: Web3, token: str, source: str | None) -> int | None:
    """Persen pajak tertinggi yang bisa dibaca; None bila tidak ada sinyal."""
    contract = w3.eth.contract(
        address=pancakeswap.checksum(token), abi=_getter_abi()
    )
    found: list[int] = []
    for name in TAX_GETTERS:
        try:
            found.append(int(contract.functions[name]().call()))
        except Exception:
            continue
    if not found and source:
        found = [int(value) for value in TAX_RE.findall(source)]
    if not found:
        return None
    return min(BPS, max(found))


def owner_state(w3: Web3, token: str) -> dict[str, Any]:
    """Status owner: renounced atau masih memegang saham supply."""
    contract = w3.eth.contract(
        address=pancakeswap.checksum(token), abi=OWNER_ABI
    )
    try:
        owner = str(contract.functions.owner().call()).lower()
    except Exception:
        return {"renounced": False, "dev_holding_bps": None}
    if int(owner, 16) == 0:
        return {"renounced": True, "dev_holding_bps": 0}
    token_contract = w3.eth.contract(
        address=pancakeswap.checksum(token), abi=pancakeswap.ERC20_ABI
    )
    try:
        supply = int(token_contract.functions.totalSupply().call())
        held = int(
            token_contract.functions.balanceOf(pancakeswap.checksum(owner)).call()
        )
    except Exception:
        return {"renounced": False, "dev_holding_bps": None}
    return {
        "renounced": False,
        "dev_holding_bps": min(BPS, held * BPS // supply) if supply else None,
    }


def is_dead(
    *,
    swap_count_value: int,
    tax_bps_value: int | None,
    lp_burn_bps_value: int,
    owner: dict[str, Any],
    cfg: Any,
) -> tuple[bool, str]:
    """Putuskan kandidat "mati". Kembalian (lolos, alasan gagal pertama).

    Sinyal lp/tax/renounce TIDAK menolak sendiri-sendiri: ketiganya sering tidak
    terbaca saat screen (cache source belum ada, owner belum renounce, LP tak pernah
    dibakar). Yang menolak hanya volume, dan volume hanya menolak bila tidak ada
    satu pun sinyal pendukung.
    """
    if swap_count_value > cfg.max_swaps_window:
        return False, f"terlalu hidup: {swap_count_value} swap > {cfg.max_swaps_window}"

    lp_ok = lp_burn_bps_value >= cfg.min_lp_burn_bps
    high_tax = tax_bps_value is not None and tax_bps_value >= cfg.min_tax_bps
    has_signal = lp_ok or high_tax or owner["renounced"]

    if not has_signal and swap_count_value > cfg.max_swaps_window // 4:
        return False, (
            f"tanpa sinyal mati dan masih aktif ({swap_count_value} swap, "
            f"lp {lp_burn_bps_value}bps, tax {tax_bps_value})"
        )
    return True, ""


def _getter_abi() -> list[dict[str, Any]]:
    return [
        {
            "inputs": [],
            "name": name,
            "outputs": [{"internalType": "uint256", "name": "", "type": "uint256"}],
            "stateMutability": "view",
            "type": "function",
        }
        for name in TAX_GETTERS
    ]