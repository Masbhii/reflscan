from types import SimpleNamespace

from reflscan.crawler import sourcify


class FakeResponse:
    def __init__(self, status_code: int, payload: object) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> object:
        return self._payload


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self._response = response
        self.calls: list[str] = []

    def get(self, url: str, **_kwargs) -> FakeResponse:
        self.calls.append(url)
        return self._response


def test_404_berarti_tidak_terverifikasi():
    session = FakeSession(FakeResponse(404, {}))
    result = sourcify.fetch_source("bsc", "0x" + "11" * 20, session=session)
    assert result.verified is False
    assert result.source_code == ""


def test_memilih_berkas_terpanjang():
    payload = {
        "sources": {
            "a.sol": {"content": "contract A {}"},
            "b.sol": {"content": "contract B { uint256 x; uint256 y; }"},
        },
        "abi": [],
    }
    session = FakeSession(FakeResponse(200, payload))
    result = sourcify.fetch_source("bsc", "0x" + "22" * 20, session=session)
    assert result.verified is True
    assert result.source_code.startswith("contract B")
    assert result.multi_file is True