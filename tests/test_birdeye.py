"""Test klien Birdeye: NotConfigured tanpa key, header/parameter, error, retry."""

import json
from pathlib import Path
from typing import Any

import pytest
import responses
from responses import matchers
from responses.registries import OrderedRegistry

from reflscan.crawler import birdeye

API_KEY = "TESTKEY"
URL = birdeye.BASE_URL + birdeye.TOKEN_LIST_PATH
FIXTURE = Path(__file__).parent / "fixtures" / "birdeye_token_list.json"


def _items() -> list[dict[str, Any]]:
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return payload["data"]["items"]


def _params() -> dict[str, str]:
    return {
        "sort_by": "liquidity",
        "sort_type": "desc",
        "min_liquidity": "10000.0",
        "limit": "100",
        "offset": "0",
    }


def _no_sleep(_seconds: float) -> None:
    return None


@pytest.fixture(autouse=True)
def _reset_throttle() -> None:
    birdeye._last_request_at = 0.0


def test_missing_key_raises_not_configured() -> None:
    with pytest.raises(birdeye.NotConfigured):
        birdeye.fetch_token_list("bsc", 10000.0, api_key="", sleep=_no_sleep)


def test_limit_out_of_range_raises() -> None:
    with pytest.raises(ValueError, match="limit"):
        birdeye.fetch_token_list("bsc", 1.0, limit=101, api_key=API_KEY, sleep=_no_sleep)


def test_unknown_chain_raises() -> None:
    with pytest.raises(birdeye.BirdeyeError, match="chain tidak dikenal"):
        birdeye.fetch_token_list("solana", 1.0, api_key=API_KEY, sleep=_no_sleep)  # type: ignore[arg-type]


@responses.activate
def test_sends_documented_headers_and_params() -> None:
    responses.get(
        URL,
        match=[
            matchers.header_matcher({"X-API-KEY": API_KEY, "x-chain": "bsc"}),
            matchers.query_param_matcher(_params()),
        ],
        json={"success": True, "data": {"items": _items(), "hasNext": False}},
    )

    result = birdeye.fetch_token_list(
        "bsc", 10000.0, api_key=API_KEY, sleep=_no_sleep
    )

    assert result == _items()
    assert len(responses.calls) == 1


@responses.activate
def test_ethereum_chain_uses_its_header_value() -> None:
    responses.get(
        URL,
        match=[matchers.header_matcher({"x-chain": "ethereum"})],
        json={"success": True, "data": {"items": [], "hasNext": False}},
    )

    birdeye.fetch_token_list("ethereum", 1.0, api_key=API_KEY, sleep=_no_sleep)

    assert len(responses.calls) == 1


@responses.activate
def test_unsuccessful_payload_raises_with_message() -> None:
    responses.get(URL, json={"success": False, "message": "Unauthorized"})

    with pytest.raises(birdeye.BirdeyeError, match="Unauthorized"):
        birdeye.fetch_token_list("bsc", 1.0, api_key=API_KEY, sleep=_no_sleep)


@responses.activate
def test_forbidden_status_reports_message() -> None:
    responses.get(URL, status=403, json={"success": False, "message": "Access Denied"})

    with pytest.raises(birdeye.BirdeyeError, match="Access Denied"):
        birdeye.fetch_token_list("bsc", 1.0, api_key=API_KEY, sleep=_no_sleep)


@responses.activate(registry=OrderedRegistry)
def test_429_is_retried_then_succeeds() -> None:
    responses.get(URL, status=429, json={"success": False, "message": "Too many requests"})
    responses.get(URL, json={"success": True, "data": {"items": [], "hasNext": False}})

    birdeye.fetch_token_list("bsc", 1.0, api_key=API_KEY, sleep=_no_sleep)

    assert len(responses.calls) == 2


@responses.activate(registry=OrderedRegistry)
def test_gives_up_after_max_attempts() -> None:
    for _ in range(birdeye.MAX_ATTEMPTS):
        responses.get(URL, status=500, json={"success": False, "message": "boom"})

    with pytest.raises(birdeye.BirdeyeError, match="percobaan"):
        birdeye.fetch_token_list("bsc", 1.0, api_key=API_KEY, sleep=_no_sleep)

    assert len(responses.calls) == birdeye.MAX_ATTEMPTS


@responses.activate
def test_throttle_pauses_between_calls() -> None:
    responses.get(URL, json={"success": True, "data": {"items": [], "hasNext": False}})
    delays: list[float] = []

    birdeye.fetch_token_list("bsc", 1.0, api_key=API_KEY, sleep=delays.append)
    birdeye.fetch_token_list("bsc", 1.0, api_key=API_KEY, sleep=delays.append)

    assert len(delays) == 1
    assert 0 < delays[0] <= birdeye.MIN_REQUEST_INTERVAL


def test_has_next_reads_both_spellings() -> None:
    assert birdeye.has_next({"data": {"hasNext": True}}) is True
    assert birdeye.has_next({"data": {"has_next": True}}) is True
    assert birdeye.has_next({"data": {"items": []}}) is False
    assert birdeye.has_next("bukan object") is False
