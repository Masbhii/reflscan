"""Koneksi chain, pemilihan factory/wrapped native, dan pencarian pair."""

from web3 import Web3

from reflscan import rpc as rpc_pool
from reflscan.liquidity import pancakeswap, uniswap
from reflscan.models import Chain

CHAIN_IDS: dict[str, int] = {"bsc": 56, "eth": 1}


class ChainMismatch(RuntimeError):
    """RPC menjawab chainId yang tidak sesuai permintaan (RPC salah / proxy)."""


def connect(rpc_url: str | None, chain: Chain) -> Web3:
    """Buka koneksi HTTP; chainId selalu diverifikasi terhadap chain yang diminta."""
    if rpc_url:
        w3 = Web3(Web3.HTTPProvider(rpc_url, request_kwargs={"timeout": 15}))
        if not w3.is_connected():
            raise ConnectionError(f"tidak bisa terhubung ke RPC: {rpc_url}")
    else:
        w3 = rpc_pool.connect(chain)

    actual = int(w3.eth.chain_id)
    expected = CHAIN_IDS[chain]
    if actual != expected:
        raise ChainMismatch(
            f"RPC melaporkan chainId {actual}, bukan {expected} ({chain}); "
            "periksa BSC_RPC_URL / ETH_RPC_URL"
        )
    return w3


def wrapped_for(chain: Chain) -> str:
    """Wrapped native chain ini (WBNB / WETH)."""
    return pancakeswap.WBNB_BSC if chain == "bsc" else uniswap.WETH_ETH


def factory_and_wrapped(chain: Chain) -> tuple[str, str]:
    """(factory, wrapped native) untuk chain ini."""
    if chain == "bsc":
        return pancakeswap.PANCAKESWAP_V2_FACTORY, pancakeswap.WBNB_BSC
    return uniswap.UNISWAP_V2_FACTORY, uniswap.WETH_ETH


def find_pair(w3: Web3, chain: Chain, token: str) -> str | None:
    """Pair token/wrapped di factory chain ini, atau None."""
    factory, wrapped = factory_and_wrapped(chain)
    return pancakeswap.get_pair(w3, factory, token, wrapped)