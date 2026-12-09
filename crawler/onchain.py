"""Enumerasi pair langsung dari factory V2: sumber kandidat tanpa API key.

`allPairs(i)` berurutan sesuai pembuatan, sehingga indeks rendah = pair lama
(target proyek ini). Factory dan wrapped native dipilih per chain oleh
`liquidity.factory_and_wrapped`; modul ini tidak menyimpan alamat sendiri.
"""

import logging
from collections.abc import Iterator

from web3 import Web3

from reflscan.liquidity import factory_and_wrapped, pancakeswap
from reflscan.models import Chain

log = logging.getLogger(__name__)


def pair_count(w3: Web3, chain: Chain) -> int:
    factory, _ = factory_and_wrapped(chain)
    contract = w3.eth.contract(
        address=pancakeswap.checksum(factory), abi=pancakeswap.FACTORY_ABI
    )
    return int(contract.functions.allPairsLength().call())


def iter_pairs(
    w3: Web3, chain: Chain, *, start: int, limit: int
) -> Iterator[tuple[int, str]]:
    """(indeks, alamat pair) berurutan menaik dari `start`."""
    factory, _ = factory_and_wrapped(chain)
    contract = w3.eth.contract(
        address=pancakeswap.checksum(factory), abi=pancakeswap.FACTORY_ABI
    )
    total = pair_count(w3, chain)
    if start >= total:
        log.warning("start %d >= total pair %d", start, total)
        return
    for index in range(start, min(start + limit, total)):
        try:
            yield index, str(contract.functions.allPairs(index).call()).lower()
        except Exception as exc:
            log.warning("allPairs(%d) gagal: %s", index, exc)