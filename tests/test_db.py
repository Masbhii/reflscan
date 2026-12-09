"""Test reflscan.db v2: schema, migrasi idempoten, CRUD, penyimpanan BIGINT."""

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from reflscan import db
from reflscan.models import ExploitProof

TOKEN = "0x00000000000000000000000000000000000000aa"
PAIR = "0x00000000000000000000000000000000000000bb"
WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"

# Schema v1 (sebelum v2) untuk menguji migrasi database lama.
V1_SCHEMA = """
CREATE TABLE tokens(
  address TEXT PRIMARY KEY, chain TEXT, symbol TEXT, decimals INTEGER,
  liquidity_bnb REAL, source_verified INTEGER, created_at TEXT);
CREATE TABLE pairs(
  address TEXT PRIMARY KEY, chain TEXT, token TEXT, wbnb TEXT,
  reserve_wbnb REAL, updated_at TEXT);
CREATE TABLE findings(
  id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT, pair TEXT,
  stage TEXT, payload_json TEXT, created_at TEXT);
CREATE TABLE exploits(
  id INTEGER PRIMARY KEY AUTOINCREMENT, finding_id INTEGER,
  passed INTEGER, profit_wbnb REAL, stdout_path TEXT, created_at TEXT);
"""


@pytest.fixture()
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = db.connect(tmp_path / "test.db")
    db.init_db(connection)
    yield connection
    connection.close()


@pytest.fixture()
def v1_conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    connection = db.connect(tmp_path / "v1.db")
    connection.executescript(V1_SCHEMA)
    connection.execute(
        "INSERT INTO findings(token, stage, payload_json, created_at)"
        " VALUES(?, 'analyze', '{}', ?)",
        (TOKEN, db.utc_now()),
    )
    connection.commit()
    yield connection
    connection.close()


# ── schema & migrasi ──────────────────────────────────────────────────────────


def test_init_db_creates_all_tables(conn: sqlite3.Connection) -> None:
    names = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert {"tokens", "pairs", "findings", "exploits"} <= names


def test_init_db_is_idempotent(conn: sqlite3.Connection) -> None:
    db.upsert_token(conn, address=TOKEN, chain="bsc", symbol="SAFE")
    db.init_db(conn)
    assert db.get_token(conn, TOKEN) is not None


def test_pairs_has_token_direction_columns(conn: sqlite3.Connection) -> None:
    assert {"reserve_token", "token_is_token0"} <= db.column_names(conn, "pairs")


def test_exploits_has_all_v2_columns(conn: sqlite3.Connection) -> None:
    expected = {
        "token",
        "pair",
        "chain",
        "block",
        "passed",
        "failure_reason",
        "pair_excluded",
        "burn1_amount",
        "burn2_amount",
        "burn_variant",
        "inflation_factor",
        "wbnb_received_wei",
        "profit_ratio_vs_reserve",
        "pair_poisoned",
        "stdout_path",
    }
    assert expected <= db.column_names(conn, "exploits")


def test_migrate_v2_on_fresh_db_adds_nothing(conn: sqlite3.Connection) -> None:
    assert db.migrate_v2(conn) == []


def test_migrate_v2_adds_missing_columns_on_v1_database(
    v1_conn: sqlite3.Connection,
) -> None:
    added = db.migrate_v2(v1_conn)

    assert "exploits.wbnb_received_wei" in added
    assert "pairs.reserve_token" in added
    assert "findings.evidence_json" in added
    assert {"reserve_token", "token_is_token0"} <= db.column_names(v1_conn, "pairs")
    assert {"rule", "severity", "evidence_json"} <= db.column_names(v1_conn, "findings")


def test_migrate_v2_is_idempotent(v1_conn: sqlite3.Connection) -> None:
    first = db.migrate_v2(v1_conn)
    second = db.migrate_v2(v1_conn)

    assert first
    assert second == []


def test_migrate_v2_preserves_v1_rows(v1_conn: sqlite3.Connection) -> None:
    db.migrate_v2(v1_conn)

    row = v1_conn.execute("SELECT * FROM findings").fetchone()
    assert row is not None
    assert row["token"] == TOKEN
    assert row["stage"] == "analyze"


def test_column_names_rejects_invalid_identifier(conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="nama tabel tidak valid"):
        db.column_names(conn, "pairs; DROP TABLE tokens")


# ── tokens ────────────────────────────────────────────────────────────────────


def test_upsert_token_keeps_previous_values(conn: sqlite3.Connection) -> None:
    db.upsert_token(conn, address=TOKEN, chain="bsc", symbol="SAFE", decimals=9)
    db.upsert_token(conn, address=TOKEN, chain="bsc", liquidity_bnb=42.5)

    row = db.get_token(conn, TOKEN)
    assert row is not None
    assert row["symbol"] == "SAFE"
    assert row["decimals"] == 9
    assert row["liquidity_bnb"] == 42.5
    assert conn.execute("SELECT COUNT(*) FROM tokens").fetchone()[0] == 1


def test_upsert_token_normalizes_case(conn: sqlite3.Connection) -> None:
    db.upsert_token(conn, address=TOKEN, chain="bsc")
    db.upsert_token(conn, address=TOKEN.upper(), chain="bsc")

    assert conn.execute("SELECT COUNT(*) FROM tokens").fetchone()[0] == 1
    assert db.get_token(conn, TOKEN.upper()) is not None


def test_list_tokens_filters_and_orders(conn: sqlite3.Connection) -> None:
    db.upsert_token(conn, address="0x01", chain="bsc", liquidity_bnb=5.0)
    db.upsert_token(conn, address="0x02", chain="bsc", liquidity_bnb=50.0)
    db.upsert_token(conn, address="0x03", chain="eth")

    assert [row["address"] for row in db.list_tokens(conn)] == ["0x02", "0x01", "0x03"]
    assert len(db.list_tokens(conn, min_liquidity=10.0)) == 1
    assert [row["address"] for row in db.list_tokens(conn, chain="eth")] == ["0x03"]


def test_get_token_unknown_returns_none(conn: sqlite3.Connection) -> None:
    assert db.get_token(conn, TOKEN) is None


# ── pairs ─────────────────────────────────────────────────────────────────────


def test_upsert_pair_stores_direction_and_reserves(conn: sqlite3.Connection) -> None:
    big_reserve = 10**30

    db.upsert_pair(
        conn,
        address=PAIR,
        chain="bsc",
        token=TOKEN,
        wbnb=WBNB,
        reserve_wbnb=12.5,
        reserve_token=big_reserve,
        token_is_token0=True,
    )

    row = db.get_pair(conn, PAIR)
    assert row is not None
    assert row["reserve_wbnb"] == 12.5
    assert row["reserve_token"] == str(big_reserve)
    assert row["token_is_token0"] == 1


def test_upsert_pair_updates_reserve(conn: sqlite3.Connection) -> None:
    for reserve in (12.0, 20.0):
        db.upsert_pair(
            conn,
            address=PAIR,
            chain="bsc",
            token=TOKEN,
            wbnb=WBNB,
            reserve_wbnb=reserve,
            reserve_token=1,
            token_is_token0=False,
        )

    row = db.get_pair(conn, PAIR)
    assert row is not None
    assert row["reserve_wbnb"] == 20.0
    assert row["updated_at"]


def test_list_pairs_orders_by_reserve_desc(conn: sqlite3.Connection) -> None:
    db.upsert_pair(
        conn,
        address=PAIR,
        chain="bsc",
        token=TOKEN,
        wbnb=WBNB,
        reserve_wbnb=20.0,
        reserve_token=1,
        token_is_token0=True,
    )
    db.upsert_pair(
        conn,
        address="0xcc",
        chain="bsc",
        token=TOKEN,
        wbnb=WBNB,
        reserve_wbnb=1.0,
        reserve_token=1,
        token_is_token0=True,
    )

    assert [row["address"] for row in db.list_pairs(conn, min_reserve=10.0)] == [PAIR]


# ── findings ──────────────────────────────────────────────────────────────────


def test_add_finding_stores_evidence_json(conn: sqlite3.Connection) -> None:
    finding_id = db.add_finding(
        conn,
        token=TOKEN,
        pair=PAIR,
        rule="reflection-burn-pair-inflation",
        severity="critical",
        evidence={"writes_r_total": False, "pair_hardcoded": False},
    )

    assert finding_id == 1
    rows = db.list_findings(conn, rule="reflection-burn-pair-inflation")
    assert len(rows) == 1
    assert json.loads(rows[0]["evidence_json"]) == {
        "writes_r_total": False,
        "pair_hardcoded": False,
    }
    assert rows[0]["pair"] == PAIR


# ── exploits ──────────────────────────────────────────────────────────────────


def test_add_exploit_roundtrip_stores_bigints_as_text(conn: sqlite3.Connection) -> None:
    wbnb_received = 10**19

    exploit_id = db.add_exploit(
        conn,
        ExploitProof(
            token=TOKEN,
            pair=PAIR,
            chain="bsc",
            block=28_000_000,
            passed=True,
            pair_excluded=True,
            burn1_amount=10**24,
            burn2_amount=3 * 10**9,
            burn_variant=0,
            inflation_factor=1.5e9,
            wbnb_received_wei=wbnb_received,
            profit_ratio_vs_reserve=0.99,
            pair_poisoned=True,
            stdout_path="logs/forge.txt",
        ),
    )

    assert exploit_id == 1
    row = db.list_exploits(conn)[0]
    assert row["passed"] == 1
    assert row["burn1_amount"] == str(10**24)
    assert row["wbnb_received_wei"] == str(wbnb_received)
    assert row["pair_poisoned"] == 1
    assert row["stdout_path"] == "logs/forge.txt"


def test_add_exploit_keeps_none_for_absent_steps(conn: sqlite3.Connection) -> None:
    db.add_exploit(
        conn,
        ExploitProof(
            token=TOKEN,
            pair=PAIR,
            chain="bsc",
            block=1,
            passed=False,
            failure_reason="step0_pair_not_excluded",
        ),
    )

    row = db.list_exploits(conn)[0]
    assert row["burn2_amount"] is None
    assert row["failure_reason"] == "step0_pair_not_excluded"


def test_list_exploits_filters_by_passed(conn: sqlite3.Connection) -> None:
    db.add_exploit(
        conn, ExploitProof(token=TOKEN, pair=PAIR, chain="bsc", block=1, passed=True)
    )
    db.add_exploit(
        conn,
        ExploitProof(
            token=TOKEN,
            pair=PAIR,
            chain="bsc",
            block=1,
            passed=False,
            failure_reason="step2_inflation_too_small",
        ),
    )

    assert len(db.list_exploits(conn)) == 2
    assert len(db.list_exploits(conn, passed=True)) == 1
    assert db.list_exploits(conn, passed=False)[0]["failure_reason"] == (
        "step2_inflation_too_small"
    )


# ── transaksi ─────────────────────────────────────────────────────────────────


def test_transaction_rolls_back_on_error(conn: sqlite3.Connection) -> None:
    with pytest.raises(RuntimeError):
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO tokens(address, chain, created_at) VALUES(?, ?, ?)",
                ("0xdead", "bsc", db.utc_now()),
            )
            raise RuntimeError("boom")

    assert db.get_token(conn, "0xdead") is None
