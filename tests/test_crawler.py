"""Test crawler DexScreener: parsing, batching, 404, retry, dan backoff.

Fixture `fixtures/dexscreener_resp.json` meniru bentuk respons asli
(`{"schemaVersion": "1.0.0", "pairs": [...]}`) termasuk field yang kadang hilang.
Test integrasi hanya jalan bila RUN_INTEGRATION=1.
"""

import json
import os
from pathlib import Path
from typing import Any

import pytest
import responses
from responses.registries import OrderedRegistry

from reflscan.crawler import dexscreener

WBNB = "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"
URL = f"{dexscreener.BASE_URL}/{WBNB}"
FIXTURE = Path(__file__).parent / "fixtures" / "dexscreener_resp.json"


def _payload() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _no_sleep(_seconds: float) -> None:
    return None


@responses.activate
def test_fetch_tokens_returns_pairs() -> None:
    payload = _payload()
    responses.get(URL, json=payload)

    pairs = dexscreener.fetch_tokens([WBNB], sleep=_no_sleep)

    assert pairs == payload["pairs"]
    assert len(responses.calls) == 1


@responses.activate
def test_empty_addresses_makes_no_request() -> None:
    assert dexscreener.fetch_tokens([], sleep=_no_sleep) == []
    assert len(responses.calls) == 0


@responses.activate
def test_addresses_are_batched_by_thirty() -> None:
    addresses = [f"0x{index:040x}" for index in range(31)]
    first = f"{dexscreener.BASE_URL}/{','.join(addresses[:30])}"
    second = f"{dexscreener.BASE_URL}/{addresses[30]}"
    responses.get(first, json={"pairs": []})
    responses.get(second, json={"pairs": []})

    dexscreener.fetch_tokens(addresses, sleep=_no_sleep)

    assert len(responses.calls) == 2
    assert responses.calls[1].request.url == second


@responses.activate
def test_404_returns_empty_list() -> None:
    responses.get(URL, status=404, json={"error": "Token not found"})

    assert dexscreener.fetch_tokens([WBNB], sleep=_no_sleep) == []
    assert len(responses.calls) == 1


@responses.activate
def test_missing_pairs_key_returns_empty_list() -> None:
    responses.get(URL, json={"schemaVersion": "1.0.0"})

    assert dexscreener.fetch_tokens([WBNB], sleep=_no_sleep) == []


@responses.activate
def test_non_json_body_returns_empty_list() -> None:
    responses.get(URL, body="<html>rate limited</html>", status=200, content_type="text/html")

    assert dexscreener.fetch_tokens([WBNB], sleep=_no_sleep) == []


@responses.activate(registry=OrderedRegistry)
def test_429_is_retried_then_succeeds() -> None:
    payload = _payload()
    responses.get(URL, status=429, json={"error": "Too many requests"})
    responses.get(URL, json=payload)

    pairs = dexscreener.fetch_tokens([WBNB], sleep=_no_sleep)

    assert pairs == payload["pairs"]
    assert len(responses.calls) == 2


@responses.activate(registry=OrderedRegistry)
def test_backoff_delays_double() -> None:
    delays: list[float] = []
    payload = _payload()
    responses.get(URL, status=502)
    responses.get(URL, status=503)
    responses.get(URL, json=payload)

    dexscreener.fetch_tokens([WBNB], sleep=delays.append)

    expected = [
        dexscreener.BACKOFF_BASE_SECONDS,
        dexscreener.BACKOFF_BASE_SECONDS * 2,
    ]
    assert delays == expected


@responses.activate(registry=OrderedRegistry)
def test_gives_up_after_max_attempts() -> None:
    for _ in range(dexscreener.MAX_ATTEMPTS):
        responses.get(URL, status=503)

    with pytest.raises(dexscreener.DexScreenerError):
        dexscreener.fetch_tokens([WBNB], sleep=_no_sleep)

    assert len(responses.calls) == dexscreener.MAX_ATTEMPTS


@responses.activate
def test_client_error_is_not_retried() -> None:
    responses.get(URL, status=400, json={"error": "bad request"})

    with pytest.raises(dexscreener.DexScreenerError):
        dexscreener.fetch_tokens([WBNB], sleep=_no_sleep)

    assert len(responses.calls) == 1


@pytest.mark.skipif(
    os.getenv("RUN_INTEGRATION") != "1",
    reason="set RUN_INTEGRATION=1 untuk memanggil API DexScreener sungguhan",
)
def test_fetch_tokens_live() -> None:
    pairs = dexscreener.fetch_tokens([WBNB])

    assert pairs
    assert all("pairAddress" in pair for pair in pairs)



@responses.activate
def test_fetch_latest_profiles_reads_array() -> None:
    profiles = [
        {"chainId": "bsc", "tokenAddress": "0x4E6daA2671e40CA61319986bA9A883f01d7c7777"},
        {"chainId": "solana", "tokenAddress": "7zrK5g6gpstyhRaUiSxx9tekyXqYN1k2gYCNptX1pump"},
    ]
    responses.get(dexscreener.PROFILES_URL, json=profiles)

    result = dexscreener.fetch_latest_profiles(sleep=_no_sleep)

    assert result == profiles
    assert len(responses.calls) == 1


@responses.activate
def test_fetch_latest_profiles_non_array_returns_empty() -> None:
    responses.get(dexscreener.PROFILES_URL, json={"pairs": []})

    assert dexscreener.fetch_latest_profiles(sleep=_no_sleep) == []



@responses.activate
def test_bare_array_body_is_accepted() -> None:
    """Bentuk /tokens/v1/{chainId}/{addresses}: array langsung, tanpa pembungkus."""
    pairs = _payload()["pairs"]
    responses.get(URL, json=pairs)

    assert dexscreener.fetch_tokens([WBNB], sleep=_no_sleep) == pairs


@responses.activate
def test_array_body_is_filtered_to_objects() -> None:
    responses.get(URL, json=[{"pairAddress": "0xaa"}, "bukan object", 7])

    assert dexscreener.fetch_tokens([WBNB], sleep=_no_sleep) == [
        {"pairAddress": "0xaa"}
    ]


# ── batas waktu crawl (v2) ────────────────────────────────────────────────────


def test_bounded_deadline_is_disabled_by_default() -> None:
    deadline = dexscreener.BoundedDeadline(None)

    assert deadline.remaining() is None
    assert deadline.exceeded() is False
    assert deadline.deadline_hit is False


def test_bounded_deadline_reports_exhaustion() -> None:
    deadline = dexscreener.BoundedDeadline(0.0)

    assert deadline.remaining() is not None
    assert deadline.exceeded() is True
    assert deadline.deadline_hit is True


def test_bounded_deadline_clamps_request_timeout() -> None:
    deadline = dexscreener.BoundedDeadline(3.0)
    request_timeout = 10

    effective = deadline.clamp(request_timeout)

    assert 0 < effective <= request_timeout


@responses.activate
def test_fetch_tokens_stops_when_deadline_exhausted() -> None:
    """Dengan deadline 0 detik, tidak ada request yang dikirim dan tidak ada klaim."""
    deadline = dexscreener.BoundedDeadline(0.0)

    assert dexscreener.fetch_tokens([WBNB], sleep=_no_sleep, deadline=deadline) == []
    assert len(responses.calls) == 0
    assert deadline.deadline_hit is True


@responses.activate
def test_fetch_latest_profiles_respects_deadline() -> None:
    deadline = dexscreener.BoundedDeadline(0.0)

    assert dexscreener.fetch_latest_profiles(sleep=_no_sleep, deadline=deadline) == []
    assert len(responses.calls) == 0
