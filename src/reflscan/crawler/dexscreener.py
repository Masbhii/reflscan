"""Klien DexScreener tanpa API key.

Endpoint yang dipakai:

- GET https://api.dexscreener.com/latest/dex/tokens/{addr1},{addr2},...
  maksimal 30 alamat per request, respons `{"schemaVersion": ..., "pairs": [...]}`,
  token tak dikenal -> HTTP 404 (diperlakukan sebagai daftar kosong).
- GET https://api.dexscreener.com/token-profiles/latest/v1
  respons berupa **array** (bukan dibungkus `pairs`), berisi `chainId` +
  `tokenAddress`; dipakai sebagai sumber benih saat Birdeye tidak tersedia.

Retry ditulis manual (bukan tenacity) supaya jeda bisa disuntik dari test tanpa
memanggil `time.sleep` sungguhan.
"""

import logging
import time
from collections.abc import Callable, Iterator
from typing import Any

import requests

BASE_URL = "https://api.dexscreener.com/latest/dex/tokens"
PROFILES_URL = "https://api.dexscreener.com/token-profiles/latest/v1"
MAX_ADDRESSES_PER_REQUEST = 30
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 1.0
TIMEOUT_SECONDS = 10
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

log = logging.getLogger(__name__)

HttpGet = Callable[..., requests.Response]
Sleep = Callable[[float], None]


class DexScreenerError(RuntimeError):
    """DexScreener gagal setelah seluruh percobaan, atau membalas error non-retry."""


class BoundedDeadline:
    """Batas waktu pilihan untuk satu rangkaian request.

    `timeout_seconds=None` berarti tanpa batas, dan `remaining()` mengembalikan
    None. Bila batas diisi, setiap request memakai `min(TIMEOUT_SECONDS, sisa)`
    sehingga tidak ada satu request pun yang bisa melewati anggaran.
    """

    def __init__(self, timeout_seconds: float | None) -> None:
        self._total = timeout_seconds
        self._start = time.monotonic()
        self.deadline_hit = False

    @property
    def bounded(self) -> bool:
        return self._total is not None

    def remaining(self) -> float | None:
        if self._total is None:
            return None
        return self._total - (time.monotonic() - self._start)

    def clamp(self, request_timeout: float) -> float:
        left = self.remaining()
        if left is None:
            return request_timeout
        return max(0.001, min(request_timeout, left))

    def exceeded(self) -> bool:
        left = self.remaining()
        if left is not None and left <= 0:
            self.deadline_hit = True
            return True
        return False


def fetch_tokens(
    addresses: list[str],
    *,
    session: requests.Session | None = None,
    sleep: Sleep = time.sleep,
    deadline: BoundedDeadline | None = None,
) -> list[dict[str, Any]]:
    """Ambil seluruh pair milik `addresses`, diratakan dari semua batch."""
    if not addresses:
        return []

    guard = deadline if deadline is not None else BoundedDeadline(None)
    http_get: HttpGet = session.get if session is not None else requests.get
    pairs: list[dict[str, Any]] = []

    for chunk in _chunked(addresses, MAX_ADDRESSES_PER_REQUEST):
        if guard.exceeded():
            log.warning("Batas waktu crawl habis; batch berikutnya dilewati")
            break
        url = f"{BASE_URL}/{','.join(chunk)}"
        response = _get_with_retry(url, http_get, sleep, guard)
        if response is None:
            log.info("DexScreener 404 untuk %d alamat, dilewati", len(chunk))
            continue
        payload = _json_body(response, url)
        found = _extract_pairs(payload, url)
        log.info("DexScreener: %d pair dari %d alamat", len(found), len(chunk))
        pairs.extend(found)

    return pairs


def fetch_latest_profiles(
    *,
    session: requests.Session | None = None,
    sleep: Sleep = time.sleep,
    deadline: BoundedDeadline | None = None,
) -> list[dict[str, Any]]:
    """Profil token terbaru (array JSON): sumber benih tanpa API key."""
    guard = deadline if deadline is not None else BoundedDeadline(None)
    if guard.exceeded():
        return []

    http_get: HttpGet = session.get if session is not None else requests.get
    response = _get_with_retry(PROFILES_URL, http_get, sleep, guard)
    if response is None:
        log.info("DexScreener 404 untuk profil token terbaru")
        return []

    payload = _json_body(response, PROFILES_URL)
    if not isinstance(payload, list):
        log.warning("Respons profil bukan array (%s)", type(payload).__name__)
        return []

    return [item for item in payload if isinstance(item, dict)]


def _json_body(response: requests.Response, url: str) -> object:
    try:
        return response.json()
    except (ValueError, requests.exceptions.JSONDecodeError):
        log.warning("Body bukan JSON dari %s", url)
        return None


def _chunked(items: list[str], size: int) -> Iterator[list[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _get_with_retry(
    url: str,
    http_get: HttpGet,
    sleep: Sleep,
    guard: BoundedDeadline | None = None,
) -> requests.Response | None:
    """Kembalikan respons sukses, atau None bila 404. Selain itu: retry lalu error."""
    limit = guard if guard is not None else BoundedDeadline(None)
    detail = "belum ada percobaan"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        if limit.exceeded():
            return None
        try:
            response = http_get(url, timeout=limit.clamp(TIMEOUT_SECONDS))
        except requests.RequestException as exc:
            detail = f"{type(exc).__name__}: {exc}"
        else:
            if response.status_code == 404:
                return None
            if 200 <= response.status_code < 300:
                return response
            if response.status_code not in RETRY_STATUS:
                raise DexScreenerError(f"HTTP {response.status_code} dari {url}")
            detail = f"HTTP {response.status_code}"

        if attempt < MAX_ATTEMPTS:
            sleep(BACKOFF_BASE_SECONDS * 2 ** (attempt - 1))

    raise DexScreenerError(f"{url} gagal setelah {MAX_ATTEMPTS} percobaan ({detail})")


def _extract_pairs(payload: object, url: str) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [pair for pair in payload if isinstance(pair, dict)]

    if not isinstance(payload, dict):
        log.warning("Respons bukan object JSON (%s): %s", url, type(payload).__name__)
        return []

    pairs = payload.get("pairs")
    if not isinstance(pairs, list):
        log.warning("Field 'pairs' tidak ada atau bukan list (%s)", url)
        return []

    return [pair for pair in pairs if isinstance(pair, dict)]