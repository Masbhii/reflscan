"""Gabungkan kandidat token dari Birdeye/DexScreener, buang duplikat, urutkan.

Jalur utama pipeline adalah `crawler.onchain` (tanpa API key). Modul ini hanya
dipakai bila `crawl --source` memilih agregator atau `--source auto` setelah
enumerasi on-chain. Batasannya tetap: DexScreener tidak punya endpoint "semua token",
jadi seed dari profil terbaru hanya berisi token yang sedang dipromosikan.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from reflscan.crawler import birdeye, dexscreener
from reflscan.models import Chain

log = logging.getLogger(__name__)

# Nama chain di tiap API berbeda dari nama internal kita ("eth").
BIRDEYE_CHAIN: dict[str, str] = {"bsc": "bsc", "eth": "ethereum"}
DEXSCREENER_CHAIN: dict[str, str] = {"bsc": "bsc", "eth": "ethereum"}

BirdeyeFetch = Callable[..., list[dict[str, Any]]]
DexPairsFetch = Callable[..., list[dict[str, Any]]]
ProfilesFetch = Callable[..., list[dict[str, Any]]]


@dataclass(frozen=True)
class Candidate:
    """Satu token kandidat, sudah diwakili pair terbaiknya (bila ada)."""

    chain: str
    token: str
    pair: str | None
    symbol: str | None
    decimals: int | None
    liquidity_usd: float | None
    volume_24h_usd: float | None


def collect_candidates(
    chain: Chain,
    *,
    min_liquidity_usd: float,
    max_candidates: int,
    max_volume_usd: float | None = None,
    addresses: list[str] | None = None,
    birdeye_fetch: BirdeyeFetch = birdeye.fetch_token_list,
    dexscreener_fetch: DexPairsFetch = dexscreener.fetch_tokens,
    profiles_fetch: ProfilesFetch = dexscreener.fetch_latest_profiles,
) -> list[Candidate]:
    """Kandidat siap analisis, likuiditas terbesar dulu.

    `NotConfigured` dari Birdeye memicu fallback DexScreener; error Birdeye lain
    (key salah, rate limit) dilempar ke pemanggil supaya tidak tersamar.
    """
    if chain not in DEXSCREENER_CHAIN:
        raise ValueError(f"chain tidak dikenal: {chain}")

    try:
        items = birdeye_fetch(
            BIRDEYE_CHAIN[chain],
            min_liquidity_usd,
            limit=min(100, max_candidates),
        )
    except birdeye.NotConfigured:
        log.info("Birdeye tidak dikonfigurasi, fallback ke DexScreener")
    else:
        return select(
            dedupe(candidates_from_birdeye(items, chain)),
            min_liquidity_usd=min_liquidity_usd,
            max_candidates=max_candidates,
            max_volume_usd=max_volume_usd,
        )

    seeds = addresses if addresses else seed_addresses(chain, profiles_fetch)
    if not seeds:
        log.warning("Tidak ada benih alamat untuk chain %s", chain)
        return []

    pairs = dexscreener_fetch(seeds)
    return select(
        dedupe(candidates_from_pairs(pairs, chain, seeds)),
        min_liquidity_usd=min_liquidity_usd,
        max_candidates=max_candidates,
        max_volume_usd=max_volume_usd,
    )


def seed_addresses(chain: Chain, profiles_fetch: ProfilesFetch) -> list[str]:
    """Alamat token dari profil DexScreener terbaru, hanya untuk chain ini."""
    wanted = DEXSCREENER_CHAIN[chain]
    seen: set[str] = set()
    seeds: list[str] = []

    for profile in profiles_fetch():
        if profile.get("chainId") != wanted:
            continue
        address = profile.get("tokenAddress")
        if not isinstance(address, str) or not address:
            continue
        key = address.lower()
        if key in seen:
            continue
        seen.add(key)
        seeds.append(address)

    return seeds


def candidates_from_birdeye(
    items: list[dict[str, Any]], chain: str
) -> list[Candidate]:
    """Konversi item `/defi/v3/token/list` menjadi Candidate."""
    candidates: list[Candidate] = []

    for item in items:
        address = item.get("address")
        if not isinstance(address, str) or not address:
            continue
        # Dokumentasi menamai field ini `symbols`, contoh JSON-nya `symbol`.
        symbol = item.get("symbol") or item.get("symbols")
        decimals = item.get("decimals")
        candidates.append(
            Candidate(
                chain=chain,
                token=address,
                pair=None,
                symbol=symbol if isinstance(symbol, str) else None,
                decimals=decimals if isinstance(decimals, int) else None,
                liquidity_usd=_as_float(item.get("liquidity")),
                volume_24h_usd=_as_float(item.get("volume_24h_usd")),
            )
        )

    return candidates


def candidates_from_pairs(
    pairs: list[dict[str, Any]], chain: str, addresses: list[str]
) -> list[Candidate]:
    """Konversi pair DexScreener menjadi Candidate untuk alamat yang diminta."""
    wanted = {address.lower() for address in addresses}
    expected_chain = DEXSCREENER_CHAIN[chain]
    candidates: list[Candidate] = []

    for pair in pairs:
        if pair.get("chainId") != expected_chain:
            continue
        pair_address = pair.get("pairAddress")
        liquidity = _pair_liquidity_usd(pair)
        volume = _pair_volume_24h(pair)

        for side in ("baseToken", "quoteToken"):
            token = pair.get(side)
            if not isinstance(token, dict):
                continue
            address = token.get("address")
            if not isinstance(address, str) or not address:
                continue
            if address.lower() not in wanted:
                continue
            symbol = token.get("symbol")
            candidates.append(
                Candidate(
                    chain=chain,
                    token=address,
                    pair=pair_address if isinstance(pair_address, str) else None,
                    symbol=symbol if isinstance(symbol, str) else None,
                    decimals=None,
                    liquidity_usd=liquidity,
                    volume_24h_usd=volume,
                )
            )

    return candidates


def dedupe(candidates: list[Candidate]) -> list[Candidate]:
    """Sisakan satu Candidate per (chain, token): likuiditas terbesar menang."""
    best: dict[tuple[str, str], Candidate] = {}
    order: list[tuple[str, str]] = []

    for candidate in candidates:
        key = (candidate.chain.lower(), candidate.token.lower())
        current = best.get(key)
        if current is None:
            best[key] = candidate
            order.append(key)
        elif _rank(candidate) > _rank(current):
            best[key] = candidate

    return [best[key] for key in order]


def select(
    candidates: list[Candidate],
    *,
    min_liquidity_usd: float,
    max_candidates: int,
    max_volume_usd: float | None = None,
) -> list[Candidate]:
    """Buang yang di bawah ambang likuiditas, urutkan menurun, potong jumlahnya.

    `max_volume_usd` memilih target yang dituju proyek ini: token yang **terlihat mati**
    (volume rendah) tetapi pair-nya masih menyimpan WBNB/WETH. Kandidat tanpa data volume
    tetap dipertahankan saat batas ini dipakai — data hilang bukan bukti pool hidup.
    """
    kept = [
        candidate
        for candidate in candidates
        if candidate.liquidity_usd is not None
        and candidate.liquidity_usd >= min_liquidity_usd
        and (
            max_volume_usd is None
            or candidate.volume_24h_usd is None
            or candidate.volume_24h_usd <= max_volume_usd
        )
    ]
    kept.sort(key=_rank, reverse=True)
    return kept[:max_candidates]


def _rank(candidate: Candidate) -> float:
    return candidate.liquidity_usd if candidate.liquidity_usd is not None else -1.0


def _pair_liquidity_usd(pair: dict[str, Any]) -> float | None:
    liquidity = pair.get("liquidity")
    if isinstance(liquidity, dict):
        return _as_float(liquidity.get("usd"))
    return None


def _pair_volume_24h(pair: dict[str, Any]) -> float | None:
    volume = pair.get("volume")
    if isinstance(volume, dict):
        return _as_float(volume.get("h24"))
    return None


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    return None