from reflscan.config import Settings


def test_ambang_reserve_per_chain():
    settings = Settings()
    assert settings.reserve_floor("bsc") == settings.min_reserve_wbnb
    assert settings.reserve_floor("eth") == settings.eth_min_reserve_weth
    assert settings.reserve_floor("eth") < settings.reserve_floor("bsc")


def test_tanpa_kredensial_tetap_valid():
    settings = Settings()
    assert settings.bsc_rpc_url is None
    assert settings.etherscan_api_key is None