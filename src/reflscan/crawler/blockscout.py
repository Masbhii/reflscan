"""Blockscout v2 sebagai provider ketiga: tanpa key, 404 = belum terverifikasi."""

import json

import requests

from reflscan.models import Chain, SourceResult

BASE = {"bsc": "https://bsc.blockscout.com", "eth": "https://eth.blockscout.com"}
TIMEOUT = 15


def fetch_blockscout(
    chain: Chain, address: str, *, session: requests.Session | None = None
) -> SourceResult:
    http_get = session.get if session is not None else requests.get
    url = f"{BASE[chain]}/api/v2/smart-contracts/{address}"
    response = http_get(url, timeout=TIMEOUT)
    if response.status_code == 404:
        return _empty()
    if not 200 <= response.status_code < 300:
        raise RuntimeError(f"HTTP {response.status_code} dari Blockscout")

    payload = response.json()
    source = payload.get("source_code") or ""
    if not source.strip():
        return _empty()
    abi = payload.get("abi")
    return SourceResult(
        verified=True,
        source_code=source,
        abi=json.dumps(abi) if isinstance(abi, list) else "",
        contract_name=str(payload.get("name") or ""),
        multi_file=False,
    )


def _empty() -> SourceResult:
    return SourceResult(
        verified=False, source_code="", abi="", contract_name="", multi_file=False
    )