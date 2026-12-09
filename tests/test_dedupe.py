"""Test dedupe/merge kandidat: konversi, fallback, dedupe, filter, urutan."""

from typing import Any

import pytest

from reflscan.crawler import birdeye, dedupe

WBNB = "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"
TOKEN_A = "0x1111111111111111111111111111111111111111"
TOKEN_B = "0x2222222222222222222222222222222222222222"
PAIR_A = "0xaaaa000000000000000000000000000000000000"


def _pair(
    token: str,
    liquidity_usd: float,
    *,
    chain_id: str = "bsc",
    pair_address: str = PAIR_A,
    volume_24h: float = 100.0,
) -> dict[str, Any]:
    return {
        "chainId": chain_id,
        "pairAddress": pair_address,
        "baseToken": {"address": token, "symbol": "REFL"},
        "quoteToken": {"address": WBNB, "symbol": "WBNB"},
        "liquidity": {"usd": liquidity_usd},
        "volume": {"h24": volume_24h},
    }


def test_candidates_from_birdeye_reads_both_symbol_fields() -> None:
    items = [
        {"address": TOKEN_A, "symbol": "REFL", "decimals": 9, "liquidity": 18317.25},
        {"address": TOKEN_B, "symbols": "SAFUM", "decimals": 18, "liquidity": 10640.8},
        {"address": "", "liquidity": 1.0},
        {"name": "tanpa alamat", "liquidity": 1.0},
    ]

    candidates = dedupe.candidates_from_birdeye(items, "bsc")

    assert [c.token for c in candidates] == [TOKEN_A, TOKEN_B]
    assert candidates[0].symbol == "REFL"
    assert candidates[1].symbol == "SAFUM"
    assert candidates[0].liquidity_usd == 18317.25


def test_candidates_from_pairs_keeps_only_requested_tokens() -> None:
    pairs = [
        _pair(TOKEN_A, 5000.0),
        _pair(TOKEN_B, 9000.0),
        _pair(TOKEN_A, 5000.0, chain_id="ethereum"),
    ]

    candidates = dedupe.candidates_from_pairs(pairs, "bsc", [TOKEN_A])

    assert len(candidates) == 1
    assert candidates[0].token == TOKEN_A
    assert candidates[0].pair == PAIR_A
    assert candidates[0].liquidity_usd == 5000.0
    assert candidates[0].volume_24h_usd == 100.0


def test_dedupe_keeps_best_liquidity_and_ignores_case() -> None:
    candidates = [
        dedupe.Candidate("bsc", TOKEN_A, PAIR_A, "REFL", 9, 100.0, None),
        dedupe.Candidate("bsc", TOKEN_A.upper(), "0xbbbb000000000000000000000000000000000000", "REFL", 9, 900.0, None),
    ]

    result = dedupe.dedupe(candidates)

    assert len(result) == 1
    assert result[0].liquidity_usd == 900.0


def test_select_filters_sorts_and_caps() -> None:
    candidates = [
        dedupe.Candidate("bsc", TOKEN_A, PAIR_A, "A", 9, 5.0, None),
        dedupe.Candidate("bsc", TOKEN_B, PAIR_A, "B", 9, 500.0, None),
        dedupe.Candidate("bsc", "0x3333333333333333333333333333333333333333", None, "C", 9, None, None),
        dedupe.Candidate("bsc", "0x4444444444444444444444444444444444444444", PAIR_A, "D", 9, 50.0, None),
    ]

    result = dedupe.select(candidates, min_liquidity_usd=10.0, max_candidates=2)

    assert [c.symbol for c in result] == ["B", "D"]


def test_collect_candidates_prefers_birdeye() -> None:
    calls: list[tuple[str, float, int]] = []

    def fake_birdeye(chain: str, min_liquidity_usd: float, limit: int = 100,
                     offset: int = 0) -> list[dict[str, Any]]:
        calls.append((chain, min_liquidity_usd, limit))
        return [{"address": TOKEN_A, "symbol": "REFL", "liquidity": 18317.25}]

    def forbidden_pairs(_addresses: list[str]) -> list[dict[str, Any]]:
        raise AssertionError("DexScreener tidak boleh dipanggil bila Birdeye ada")

    result = dedupe.collect_candidates(
        "bsc",
        min_liquidity_usd=1000.0,
        max_candidates=5,
        birdeye_fetch=fake_birdeye,
        dexscreener_fetch=forbidden_pairs,
    )

    assert calls == [("bsc", 1000.0, 5)]
    assert [c.token for c in result] == [TOKEN_A]


def test_collect_candidates_falls_back_to_dexscreener() -> None:
    def not_configured(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        raise birdeye.NotConfigured("tanpa key")

    profiles = [
        {"chainId": "bsc", "tokenAddress": TOKEN_A},
        {"chainId": "bsc", "tokenAddress": TOKEN_A.lower()},
        {"chainId": "solana", "tokenAddress": "So11111111111111111111111111111111111111112"},
    ]
    asked: list[list[str]] = []

    def fake_pairs(addresses: list[str]) -> list[dict[str, Any]]:
        asked.append(addresses)
        return [_pair(TOKEN_A, 5000.0), _pair(TOKEN_B, 9000.0)]

    result = dedupe.collect_candidates(
        "bsc",
        min_liquidity_usd=1000.0,
        max_candidates=10,
        birdeye_fetch=not_configured,
        dexscreener_fetch=fake_pairs,
        profiles_fetch=lambda: profiles,
    )

    assert asked == [[TOKEN_A]]
    assert [c.token for c in result] == [TOKEN_A]


def test_collect_candidates_does_not_swallow_other_birdeye_errors() -> None:
    def broken(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        raise birdeye.BirdeyeError("HTTP 401: Invalid API Key")

    with pytest.raises(birdeye.BirdeyeError):
        dedupe.collect_candidates(
            "bsc",
            min_liquidity_usd=1.0,
            max_candidates=1,
            birdeye_fetch=broken,
            dexscreener_fetch=lambda _a: [],
            profiles_fetch=lambda: [],
        )


def test_collect_candidates_uses_given_addresses_instead_of_profiles() -> None:
    def not_configured(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        raise birdeye.NotConfigured("tanpa key")

    def profiles_forbidden() -> list[dict[str, Any]]:
        raise AssertionError("profil tidak perlu diambil kalau alamat diberikan")

    asked: list[list[str]] = []

    def fake_pairs(addresses: list[str]) -> list[dict[str, Any]]:
        asked.append(addresses)
        return []

    dedupe.collect_candidates(
        "bsc",
        min_liquidity_usd=1.0,
        max_candidates=1,
        addresses=[TOKEN_B],
        birdeye_fetch=not_configured,
        dexscreener_fetch=fake_pairs,
        profiles_fetch=profiles_forbidden,
    )

    assert asked == [[TOKEN_B]]



# ── filter target "pool mati" (volume rendah) ─────────────────────────────────


def test_select_drops_high_volume_when_cap_is_set() -> None:
    candidates = [
        dedupe.Candidate("bsc", TOKEN_A, PAIR_A, "HIDUP", 9, 500.0, 75_000.0),
        dedupe.Candidate("bsc", TOKEN_B, PAIR_A, "MATI", 9, 400.0, 20.0),
    ]

    result = dedupe.select(
        candidates, min_liquidity_usd=10.0, max_candidates=5, max_volume_usd=5_000.0
    )

    assert [c.symbol for c in result] == ["MATI"]


def test_select_keeps_unknown_volume_when_cap_is_set() -> None:
    candidates = [
        dedupe.Candidate("bsc", TOKEN_A, PAIR_A, "TANPA_DATA", 9, 500.0, None),
        dedupe.Candidate("bsc", TOKEN_B, PAIR_A, "RAMAI", 9, 400.0, 90_000.0),
    ]

    result = dedupe.select(
        candidates, min_liquidity_usd=10.0, max_candidates=5, max_volume_usd=5_000.0
    )

    assert [c.symbol for c in result] == ["TANPA_DATA"]


def test_select_without_volume_cap_keeps_everything_above_liquidity() -> None:
    candidates = [
        dedupe.Candidate("bsc", TOKEN_A, PAIR_A, "RAMAI", 9, 500.0, 90_000.0),
        dedupe.Candidate("bsc", TOKEN_B, PAIR_A, "MATI", 9, 400.0, 1.0),
    ]

    result = dedupe.select(candidates, min_liquidity_usd=10.0, max_candidates=5)

    assert [c.symbol for c in result] == ["RAMAI", "MATI"]


def test_collect_candidates_passes_volume_cap_through() -> None:
    def fake_birdeye(
        chain: str, min_liquidity_usd: float, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        return [
            {"address": TOKEN_A, "symbol": "A", "liquidity": 900.0, "volume_24h_usd": 10.0},
            {"address": TOKEN_B, "symbol": "B", "liquidity": 800.0, "volume_24h_usd": 99_999.0},
        ]

    result = dedupe.collect_candidates(
        "bsc",
        min_liquidity_usd=100.0,
        max_candidates=10,
        max_volume_usd=1_000.0,
        birdeye_fetch=fake_birdeye,
    )

    assert [c.token for c in result] == [TOKEN_A]
