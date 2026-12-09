from types import SimpleNamespace

from reflscan.screen.deadness import is_dead

CFG = SimpleNamespace(min_lp_burn_bps=3000, max_swaps_window=200, min_tax_bps=300)
DEAD = {"renounced": True, "dev_holding_bps": 0}
LIVE = {"renounced": False, "dev_holding_bps": 800}


def test_terlalu_hidup_gagal():
    ok, reason = is_dead(
        swap_count_value=900, tax_bps_value=900, lp_burn_bps_value=9900,
        owner=DEAD, cfg=CFG,
    )
    assert not ok and reason.startswith("terlalu hidup")


def test_lp_burned_saja_cukup():
    ok, reason = is_dead(
        swap_count_value=3, tax_bps_value=50, lp_burn_bps_value=9900,
        owner=LIVE, cfg=CFG,
    )
    assert ok, reason


def test_tax_tinggi_saja_cukup():
    ok, reason = is_dead(
        swap_count_value=3, tax_bps_value=1500, lp_burn_bps_value=100,
        owner=LIVE, cfg=CFG,
    )
    assert ok, reason


def test_renounced_saja_cukup():
    ok, reason = is_dead(
        swap_count_value=3, tax_bps_value=None, lp_burn_bps_value=0,
        owner=DEAD, cfg=CFG,
    )
    assert ok, reason


def test_tanpa_sinyal_gagal():
    ok, reason = is_dead(
        swap_count_value=3, tax_bps_value=100, lp_burn_bps_value=100,
        owner=LIVE, cfg=CFG,
    )
    assert not ok and reason.startswith("tanpa sinyal")