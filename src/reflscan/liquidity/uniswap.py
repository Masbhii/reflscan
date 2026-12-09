"""Likuiditas Uniswap V2 di Ethereum.

Struktur kontrak dan ABI sama dengan PancakeSwap V2 (keduanya memakai V2 core yang
sama); yang berbeda hanya alamat factory/router dan wrapped token. Implementasi diambil
dari `reflscan.liquidity.pancakeswap` supaya tidak ada dua definisi ABI yang bisa
menyimpang.
"""

from web3 import Web3

from reflscan.liquidity.pancakeswap import (  # noqa: F401 (re-export sengaja)
    ERC20_ABI,
    FACTORY_ABI,
    PAIR_ABI,
    checksum,
    get_pair,
    get_reserves,
    read_pair,
    reserve_in_wbnb,
    token_is_token0,
)

UNISWAP_V2_FACTORY = "0x5C69bEe701ef814a2B6a3EDD4B1652CB9cc5aA6f"
UNISWAP_V2_ROUTER = "0x7a250d5630B4cF539739dF2C5dAcb4c659F2488D"
WETH_ETH = "0xC02aaA39b223FE8D0A0e5C4F27eAD9083C756Cc2"
# WETH 18 desimal, sama seperti WBNB; konversi memakai WBNB_DECIMALS di pancakeswap.
WETH_DECIMALS = 18


def get_weth_pair(
    w3: Web3, token: str, factory_addr: str = UNISWAP_V2_FACTORY
) -> str | None:
    """Pair token terhadap WETH di factory Uniswap V2."""
    return get_pair(w3, factory_addr, token, WETH_ETH)


def reserve_in_weth(w3: Web3, pair_addr: str) -> float:
    """Jumlah WETH yang terkunci di pair, dalam satuan token (bukan wei)."""
    return reserve_in_wbnb(w3, pair_addr, WETH_ETH)