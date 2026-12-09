"""Test crawler source code: parsing Etherscan V2, multi-file, error, throttle.

Fixture meniru respons `module=contract&action=getsourcecode` yang bentuknya
didokumentasikan di https://docs.etherscan.io/api-reference/endpoint/getsourcecode.
Test ini berada di berkas terpisah dari test_crawler.py karena menguji modul berbeda.
"""

import json
import os
from pathlib import Path
from typing import Any

import pytest
import responses
from responses import matchers
from responses.registries import OrderedRegistry

from reflscan.crawler import bscscan

TOKEN = "0x1111111111111111111111111111111111111111"
WBNB = "0xbb4CdB9CBd36B01bD1cBaEBF2De08d9173bc095c"
API_KEY = "TESTKEY"
FIXTURES = Path(__file__).parent / "fixtures"


def _fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _params(chain_id: int = 56, address: str = TOKEN) -> dict[str, str]:
    return {
        "chainid": str(chain_id),
        "module": "contract",
        "action": "getsourcecode",
        "address": address,
        "apikey": API_KEY,
    }


def _no_sleep(_seconds: float) -> None:
    return None


@pytest.fixture(autouse=True)
def _reset_throttle() -> None:
    bscscan._last_request_at = 0.0


@responses.activate
def test_fetch_source_single_file() -> None:
    responses.get(bscscan.BASE_URL, json=_fixture("etherscan_source.json"))

    result = bscscan.fetch_source(
        "bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep
    )

    assert result.verified is True
    assert result.multi_file is False
    assert result.contract_name == "ReflectSample"
    assert "contract ReflectSample" in result.source_code
    assert result.abi.startswith("[")
    assert len(responses.calls) == 1


@responses.activate
def test_request_uses_documented_query_parameters() -> None:
    responses.get(
        bscscan.BASE_URL,
        match=[matchers.query_param_matcher(_params())],
        json=_fixture("etherscan_source.json"),
    )

    bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)

    assert len(responses.calls) == 1


@responses.activate
def test_eth_chain_uses_chainid_one() -> None:
    responses.get(
        bscscan.BASE_URL,
        match=[matchers.query_param_matcher(_params(chain_id=1))],
        json=_fixture("etherscan_source.json"),
    )

    bscscan.fetch_source("eth", TOKEN, api_key=API_KEY, sleep=_no_sleep)

    assert len(responses.calls) == 1


@responses.activate
def test_multifile_returns_primary_contract() -> None:
    responses.get(bscscan.BASE_URL, json=_fixture("etherscan_source_multifile.json"))

    result = bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)

    assert result.multi_file is True
    assert result.verified is True
    assert "contract ReflectSample" in result.source_code
    assert "library Helper" not in result.source_code


@responses.activate
def test_unverified_contract_is_not_an_error() -> None:
    responses.get(
        bscscan.BASE_URL,
        json={
            "status": "0",
            "message": "NOTOK",
            "result": "Contract source code not verified",
        },
    )

    result = bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)

    assert result.verified is False
    assert result.source_code == ""
    assert result.multi_file is False


@responses.activate
def test_invalid_api_key_raises() -> None:
    responses.get(
        bscscan.BASE_URL,
        json={"status": "0", "message": "NOTOK", "result": "Invalid API Key"},
    )

    with pytest.raises(bscscan.SourceFetchError, match="Invalid API Key"):
        bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)


@responses.activate
def test_rate_limit_message_raises() -> None:
    responses.get(
        bscscan.BASE_URL,
        json={
            "status": "0",
            "message": "NOTOK",
            "result": "Max rate limit reached, please use API Key for higher rate limit",
        },
    )

    with pytest.raises(bscscan.SourceFetchError):
        bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)


def test_unknown_chain_raises() -> None:
    with pytest.raises(bscscan.SourceFetchError, match="chain tidak dikenal"):
        bscscan.fetch_source("polygon", TOKEN, api_key=API_KEY, sleep=_no_sleep)  # type: ignore[arg-type]


@responses.activate
def test_html_body_raises() -> None:
    responses.get(
        bscscan.BASE_URL,
        body="<!doctype html><html><body>docs</body></html>",
        status=200,
        content_type="text/html",
    )

    with pytest.raises(bscscan.SourceFetchError, match="bukan JSON"):
        bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)


@responses.activate(registry=OrderedRegistry)
def test_5xx_is_retried_then_succeeds() -> None:
    responses.get(bscscan.BASE_URL, status=502)
    responses.get(bscscan.BASE_URL, json=_fixture("etherscan_source.json"))

    result = bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)

    assert result.verified is True
    assert len(responses.calls) == 2


@responses.activate(registry=OrderedRegistry)
def test_gives_up_after_max_attempts() -> None:
    for _ in range(bscscan.MAX_ATTEMPTS):
        responses.get(bscscan.BASE_URL, status=503)

    with pytest.raises(bscscan.SourceFetchError, match="percobaan"):
        bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)

    assert len(responses.calls) == bscscan.MAX_ATTEMPTS


@responses.activate
def test_throttle_pauses_between_calls() -> None:
    responses.get(bscscan.BASE_URL, json=_fixture("etherscan_source.json"))
    delays: list[float] = []

    bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=delays.append)
    bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=delays.append)

    assert len(delays) == 1
    assert 0 < delays[0] <= bscscan.RATE_LIMIT_SECONDS


@pytest.mark.skipif(
    os.getenv("RUN_INTEGRATION") != "1",
    reason="set RUN_INTEGRATION=1 + ETHERSCAN_API_KEY untuk memanggil API sungguhan",
)
def test_fetch_source_live() -> None:
    result = bscscan.fetch_source("bsc", WBNB, api_key=os.environ["ETHERSCAN_API_KEY"])

    assert result.verified is True
    assert result.contract_name



# ── v2: fixture bscscan_resp.json + pemilihan berkas utama ────────────────────


@responses.activate
def test_bscscan_fixture_picks_primary_by_contract_name() -> None:
    """Fixture berisi SafeMath.sol lebih dulu; yang diambil harus ReflectToken.sol."""
    responses.get(bscscan.BASE_URL, json=_fixture("bscscan_resp.json"))

    result = bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)

    assert result.multi_file is True
    assert result.contract_name == "ReflectToken"
    assert "contract ReflectToken" in result.source_code
    assert "_rTotal" in result.source_code
    assert "library SafeMath" not in result.source_code


@responses.activate
def test_bscscan_fixture_falls_back_to_first_source_without_name_match() -> None:
    payload = _fixture("bscscan_resp.json")
    payload["result"][0]["ContractName"] = "NamaTidakCocok"
    responses.get(bscscan.BASE_URL, json=payload)

    result = bscscan.fetch_source("bsc", TOKEN, api_key=API_KEY, sleep=_no_sleep)

    assert result.multi_file is True
    assert "library SafeMath" in result.source_code


def test_multifile_primary_handles_broken_json() -> None:
    broken = '{{"sources":{'

    assert bscscan._multifile_primary(broken, "ReflectToken") == broken
