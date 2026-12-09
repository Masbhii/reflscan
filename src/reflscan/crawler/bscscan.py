"""Sumber kontrak terverifikasi lewat Etherscan API V2.

Hasil verifikasi saat build (lihat VERIFY.md):

- `api.bscscan.com` tidak lagi melayani API: seluruh host mengalihkan ke dokumentasi
  Etherscan, jadi body-nya HTML dan `json()` gagal. Path `/v2` di host itu sama saja.
- Satu-satunya jalur yang membalas JSON: `https://api.etherscan.io/v2/api` dengan
  parameter `chainid` (1 = Ethereum, 56 = BSC) dan **API key Etherscan**.
- `api.etherscan.io/api` tanpa `/v2` masih menjawab JSON tetapi berisi pesan deprecation.

Modul ini tetap bernama `bscscan` (sesuai spesifikasi) tetapi host-nya V2. Key-nya
`ETHERSCAN_API_KEY` untuk kedua chain dan **opsional**: bila kosong, pemanggil
(`crawler.sources`) melewati provider ini dan lanjut ke Sourcify/Blockscout.
"""

import json
import logging
import time
from collections.abc import Callable
from typing import Any

import requests

from reflscan.models import Chain, SourceResult

BASE_URL = "https://api.etherscan.io/v2/api"
CHAIN_IDS: dict[str, int] = {"bsc": 56, "eth": 1}
RATE_LIMIT_SECONDS = 0.25
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 1.0
TIMEOUT_SECONDS = 10
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})
NOT_VERIFIED_MARKER = "contract source code not verified"

log = logging.getLogger(__name__)

HttpGet = Callable[..., requests.Response]
Sleep = Callable[[float], None]

_last_request_at = 0.0


class SourceFetchError(RuntimeError):
    """Permintaan source gagal: key, rate limit, HTTP, atau bentuk respons asing."""


def fetch_source(
    chain: Chain,
    address: str,
    *,
    api_key: str | None = None,
    session: requests.Session | None = None,
    sleep: Sleep = time.sleep,
) -> SourceResult:
    """Ambil source terverifikasi satu kontrak.

    `api_key` diberikan eksplisit oleh test; pada pemakaian normal nilainya diambil
    dari config secara lazy supaya modul ini bisa diimpor tanpa .env.
    """
    if chain not in CHAIN_IDS:
        raise SourceFetchError(f"chain tidak dikenal: {chain}")

    resolved_key = api_key if api_key is not None else _resolve_api_key()
    http_get: HttpGet = session.get if session is not None else requests.get
    params = {
        "chainid": str(CHAIN_IDS[chain]),
        "module": "contract",
        "action": "getsourcecode",
        "address": address,
        "apikey": resolved_key,
    }

    _throttle(sleep)
    response = _get_with_retry(BASE_URL, params, http_get, sleep)

    try:
        payload: object = response.json()
    except (ValueError, requests.exceptions.JSONDecodeError):
        raise SourceFetchError(
            f"{address}: body bukan JSON dari {BASE_URL} "
            "(host dialihkan ke halaman HTML?)"
        ) from None

    return parse_source(payload, address)


def parse_source(payload: object, address: str) -> SourceResult:
    """Ubah payload `getsourcecode` menjadi SourceResult.

    `result` berupa string pada error, mis. "Contract source code not verified",
    "Invalid API Key", atau "Max rate limit reached, ...".
    """
    if not isinstance(payload, dict):
        raise SourceFetchError(f"{address}: respons bukan object JSON")

    result = payload.get("result")

    if isinstance(result, str):
        if NOT_VERIFIED_MARKER in result.lower():
            return _not_verified()
        raise SourceFetchError(f"{address}: {result}")

    if not isinstance(result, list) or not result or not isinstance(result[0], dict):
        raise SourceFetchError(f"{address}: bentuk 'result' tidak dikenal")

    entry: dict[str, Any] = result[0]
    contract_name = _as_str(entry.get("ContractName"))
    abi = _as_str(entry.get("ABI"))
    raw = _as_str(entry.get("SourceCode"))

    if not raw:
        return SourceResult(
            verified=False,
            source_code="",
            abi=abi,
            contract_name=contract_name,
            multi_file=False,
        )

    if raw.startswith("{{") and raw.endswith("}}"):
        return SourceResult(
            verified=True,
            source_code=_multifile_primary(raw, contract_name),
            abi=abi,
            contract_name=contract_name,
            multi_file=True,
        )

    return SourceResult(
        verified=True,
        source_code=raw,
        abi=abi,
        contract_name=contract_name,
        multi_file=False,
    )


def _resolve_api_key() -> str:
    """Key Etherscan, atau string kosong bila belum diisi."""
    from reflscan.config import settings

    return (settings.etherscan_api_key or "").strip()


def _not_verified() -> SourceResult:
    return SourceResult(
        verified=False,
        source_code="",
        abi="",
        contract_name="",
        multi_file=False,
    )


def _as_str(value: object) -> str:
    return value if isinstance(value, str) else ""


def _throttle(sleep: Sleep) -> None:
    """Jaga laju maksimal 5 request/detik (spesifikasi)."""
    global _last_request_at
    elapsed = time.monotonic() - _last_request_at
    if elapsed < RATE_LIMIT_SECONDS:
        sleep(RATE_LIMIT_SECONDS - elapsed)
    _last_request_at = time.monotonic()


def _get_with_retry(
    url: str, params: dict[str, str], http_get: HttpGet, sleep: Sleep
) -> requests.Response:
    detail = "belum ada percobaan"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = http_get(url, params=params, timeout=TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            detail = f"{type(exc).__name__}: {exc}"
        else:
            if 200 <= response.status_code < 300:
                return response
            if response.status_code not in RETRY_STATUS:
                raise SourceFetchError(f"HTTP {response.status_code} dari {url}")
            detail = f"HTTP {response.status_code}"

        if attempt < MAX_ATTEMPTS:
            sleep(BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))

    raise SourceFetchError(f"{url} gagal setelah {MAX_ATTEMPTS} percobaan ({detail})")


def _multifile_primary(raw: str, contract_name: str) -> str:
    """Ambil isi berkas utama dari SourceCode multi-file `{{ ... }}`.

    Utama = berkas yang nama filenya sama dengan ContractName; bila tidak ada,
    berkas pertama yang punya `content`. Kalau JSON-nya rusak, kembalikan apa adanya
    daripada membuang data.
    """
    try:
        data: object = json.loads(raw[1:-1])
    except json.JSONDecodeError:
        log.warning("SourceCode multi-file tidak bisa diparse, dikembalikan apa adanya")
        return raw

    if not isinstance(data, dict):
        return raw

    sources = data.get("sources")
    if not isinstance(sources, dict):
        return raw

    for path, entry in sources.items():
        if isinstance(entry, dict):
            content = entry.get("content")
            if isinstance(content, str) and _stem(str(path)).lower() == contract_name.lower():
                return content

    for entry in sources.values():
        if isinstance(entry, dict):
            content = entry.get("content")
            if isinstance(content, str):
                return content

    return raw


def _stem(path: str) -> str:
    return path.rsplit("/", 1)[-1].removesuffix(".sol")