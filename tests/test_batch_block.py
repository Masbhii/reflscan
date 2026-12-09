from reflscan import db as store
from reflscan.cli import _batch_targets

GATE = "reflection-burn-pair-inflation"


def test_satu_token_sekali(tmp_path):
    conn = store.connect(tmp_path / "t.db")
    store.migrate_v2(conn)
    for pair in ("0x" + "aa" * 20, "0x" + "bb" * 20):
        store.upsert_pair(
            conn, address=pair, chain="bsc", token="0x" + "11" * 20,
            wbnb="0x" + "22" * 20, reserve_wbnb=1.0, reserve_token=1,
            token_is_token0=True,
        )
    store.add_finding(
        conn, token="0x" + "11" * 20, rule=GATE, severity="high", evidence={}
    )
    assert len(_batch_targets(conn, "bsc", 5, 0.0)) == 1