"""Sourcify v2: source terverifikasi tanpa key. 404 = tidak ada di Sourcify."""

import json

import requests

from reflscan.models import Chain, SourceResult

SERVER = "https://sourcify.dev/server/v2/contract"
CHAIN_IDS = {"bsc": 56, "eth": 1}
TIMEOUT = 15


def fetch_source(
    chain: Chain, address: str, *, session: requests.Session | None = None
) -> SourceResult:
    http_get = session.get if session is not None else requests.get
    url = f"{SERVER}/{CHAIN_IDS[chain]}/{address}"
    response = http_get(url, params={"fields": "sources,abi"}, timeout=TIMEOUT)
    if response.status_code == 404:
        return _empty()
    if not 200 <= response.status_code < 300:
        raise RuntimeError(f"HTTP {response.status_code} dari Sourcify")

    payload = response.json()
    sources = payload.get("sources") if isinstance(payload, dict) else None
    if not isinstance(sources, dict) or not sources:
        return _empty()

    # Berkas terpanjang biasanya kontrak utama; berkas library lebih pendek.
    content = max(
        (
            entry.get("content", "")
            for entry in sources.values()
            if isinstance(entry, dict)
        ),
        key=len,
        default="",
    )
    abi = payload.get("abi")
    if isinstance(abi, list):
        abi_text = json.dumps(abi)
    elif isinstance(abi, str):
        abi_text = abi
    else:
        abi_text = ""
    return SourceResult(
        verified=bool(content),
        source_code=content,
        abi=abi_text,
        contract_name="",
        multi_file=len(sources) > 1,
    )


def _empty() -> SourceResult:
    return SourceResult(
        verified=False, source_code="", abi="", contract_name="", multi_file=False
    )