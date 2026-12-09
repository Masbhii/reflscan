"""Ambil source terverifikasi dengan rantai provider.

Urutan default: Sourcify -> Blockscout -> Etherscan. Dua yang pertama tanpa key, jadi
`analyze` tetap jalan tanpa `ETHERSCAN_API_KEY`. Etherscan dilewati bila key kosong
(akan selalu menjawab "Missing/Invalid API Key" dan hanya membuang waktu).
"""

import logging

import requests

from reflscan.crawler import bscscan, sourcify
from reflscan.crawler.blockscout import fetch_blockscout
from reflscan.models import Chain, SourceResult

log = logging.getLogger(__name__)

PROVIDERS = ("sourcify", "blockscout", "etherscan")


class AllProvidersFailed(RuntimeError):
    """Tidak ada provider yang memberi source; pesannya memuat sebab tiap provider."""


def fetch_any(
    chain: Chain,
    address: str,
    *,
    prefer: str = "sourcify",
    session: requests.Session | None = None,
) -> SourceResult:
    order = [prefer] + [name for name in PROVIDERS if name != prefer]
    reasons: list[str] = []

    for name in order:
        if name == "etherscan" and not _etherscan_key():
            reasons.append("etherscan: key kosong")
            continue
        try:
            result = _run(name, chain, address, session)
        except Exception as exc:
            reasons.append(f"{name}: {type(exc).__name__}: {exc}")
            continue
        if result.verified and result.source_code.strip():
            log.info("%s: source dari %s", address, name)
            return result
        reasons.append(f"{name}: tidak terverifikasi")

    raise AllProvidersFailed(f"{address}: " + " | ".join(reasons))


def _run(
    name: str, chain: Chain, address: str, session: requests.Session | None
) -> SourceResult:
    if name == "sourcify":
        return sourcify.fetch_source(chain, address, session=session)
    if name == "blockscout":
        return fetch_blockscout(chain, address, session=session)
    return bscscan.fetch_source(chain, address, session=session)


def _etherscan_key() -> str:
    from reflscan.config import settings

    return (settings.etherscan_api_key or "").strip()