"""Daftar token Birdeye, terurut likuiditas. Butuh BIRDEYE_API_KEY.

Tanpa key, `NotConfigured` dilempar dan `dedupe.collect_candidates` beralih ke
DexScreener. Error lain (401/429/HTTP) dilempar apa adanya supaya tidak tersamar
sebagai "tidak dikonfigurasi".
"""

import logging
import time
from collections.abc import Callable
from typing import Any

import requests

BASE_URL = "https://public-api.birdeye.so/defi/v3/token/list"
TIMEOUT_SECONDS = 10
MAX_ATTEMPTS = 3
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

log = logging.getLogger(__name__)

HttpGet = Callable[..., requests.Response]
Sleep = Callable[[float], None]


class NotConfigured(RuntimeError):
    """BIRDEYE_API_KEY tidak diisi."""


class BirdeyeError(RuntimeError):
    """Birdeye menjawab error yang tidak bisa dipulihkan."""


def fetch_token_list(
    chain: str,
    min_liquidity_usd: float,
    *,
    limit: int = 100,
    api_key: str | None = None,
    session: requests.Session | None = None,
    sleep: Sleep = time.sleep,
) -> list[dict[str, Any]]:
    """Satu halaman token, likuiditas menurun."""
    key = api_key if api_key is not None else _resolve_key()
    http_get: HttpGet = session.get if session is not None else requests.get
    params = {
        "sort_by": "liquidity",
        "sort_type": "desc",
        "offset": "0",
        "limit": str(max(1, min(limit, 100))),
        "min_liquidity": str(min_liquidity_usd),
    }
    headers = {"X-API-KEY": key, "x-chain": chain, "accept": "application/json"}

    response = _get_with_retry(BASE_URL, params, headers, http_get, sleep)
    try:
        payload: object = response.json()
    except (ValueError, requests.exceptions.JSONDecodeError):
        raise BirdeyeError("body bukan JSON dari Birdeye") from None

    if not isinstance(payload, dict):
        raise BirdeyeError("respons Birdeye bukan object JSON")
    data = payload.get("data")
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise BirdeyeError("field data.items tidak ada atau bukan list")
    return [item for item in items if isinstance(item, dict)]


def _resolve_key() -> str:
    from reflscan.config import settings

    key = settings.birdeye_api_key
    if not key:
        raise NotConfigured("BIRDEYE_API_KEY kosong")
    return key


def _get_with_retry(
    url: str,
    params: dict[str, str],
    headers: dict[str, str],
    http_get: HttpGet,
    sleep: Sleep,
) -> requests.Response:
    detail = "belum ada percobaan"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = http_get(
                url, params=params, headers=headers, timeout=TIMEOUT_SECONDS
            )
        except requests.RequestException as exc:
            detail = f"{type(exc).__name__}: {exc}"
        else:
            if 200 <= response.status_code < 300:
                return response
            if response.status_code in (401, 403):
                raise BirdeyeError(f"HTTP {response.status_code}: periksa BIRDEYE_API_KEY")
            if response.status_code not in RETRY_STATUS:
                raise BirdeyeError(f"HTTP {response.status_code} dari {url}")
            detail = f"HTTP {response.status_code}"
        if attempt < MAX_ATTEMPTS:
            sleep(1.0 * 2 ** (attempt - 1))
    raise BirdeyeError(f"{url} gagal setelah {MAX_ATTEMPTS} percobaan ({detail})")