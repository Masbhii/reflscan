"""Pool RPC publik tanpa API key, dengan rotasi saat endpoint gagal.

Bukan load-balancer: satu endpoint dipakai sampai gagal, lalu pindah permanen untuk
proses ini. Endpoint yang gagal dicabut. Override dari `.env` (Settings) didahulukan.
"""

import logging
from collections.abc import Callable
from typing import TypeVar

from web3 import Web3

log = logging.getLogger(__name__)
T = TypeVar("T")

PUBLIC_RPC: dict[str, tuple[str, ...]] = {
    "bsc": (
        "https://bsc-rpc.publicnode.com",
        "https://bsc.drpc.org",
        "https://1rpc.io/bnb",
        "https://bsc-dataseed.bnbchain.org",
        "https://bsc.blockrazor.xyz",
    ),
    "eth": (
        "https://ethereum-rpc.publicnode.com",
        "https://eth.drpc.org",
        "https://1rpc.io/eth",
        "https://rpc.ankr.com/eth",
    ),
}

_dead: set[str] = set()


def _override(chain: str) -> str:
    """URL dari Settings (bukan os.environ: pydantic-settings membaca .env)."""
    from reflscan.config import settings

    value = settings.bsc_rpc_url if chain == "bsc" else settings.eth_rpc_url
    return (value or "").strip()


def candidates(chain: str) -> list[str]:
    """Endpoint kandidat: override .env dulu, lalu daftar publik yang belum dicabut."""
    listed = [url for url in PUBLIC_RPC.get(chain, ()) if url not in _dead]
    override = _override(chain)
    return ([override] if override else []) + listed


def connect(chain: str) -> Web3:
    """Web3 pada endpoint pertama yang hidup."""
    for url in candidates(chain):
        try:
            w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 12}))
            if w3.is_connected():
                return w3
        except Exception as exc:
            log.warning("RPC %s gagal: %s", url, exc)
        _dead.add(url)
    raise ConnectionError(
        f"tidak ada RPC {chain} yang hidup; isi {chain.upper()}_RPC_URL"
    )


def with_failover(chain: str, fn: Callable[[Web3], T]) -> T:
    """Jalankan `fn(w3)`; ganti endpoint pada kegagalan transport."""
    last: Exception | None = None
    for url in candidates(chain):
        try:
            w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": 12}))
            return fn(w3)
        except Exception as exc:
            last = exc
            _dead.add(url)
            log.warning("RPC %s gagal saat panggilan: %s", url, exc)
    raise ConnectionError(f"seluruh RPC {chain} gagal: {last}")