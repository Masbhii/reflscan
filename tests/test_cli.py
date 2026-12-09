"""Test smoke CLI: seluruh subperintah, dengan fungsi jaringan dipalsukan."""

import json

import pytest
from types import SimpleNamespace
from typer.testing import CliRunner

from reflscan import cli
from reflscan import db as store
from reflscan.crawler.dedupe import Candidate
from reflscan.models import ExecutionPlan, ExploitProof, Pair, SourceResult, StaticFinding
from reflscan.plan.builder import PlanError

runner = CliRunner()

TOKEN = "0x" + "11" * 20
PAIR = "0x" + "22" * 20
WBNB = "0x" + "33" * 20
EXECUTOR = "0x" + "44" * 20
OTHER = "0x" + "55" * 20


def _fake_settings() -> SimpleNamespace:
    return SimpleNamespace(
        bsc_rpc_url="http://rpc-bsc",
        eth_rpc_url="http://rpc-eth",
        min_reserve_wbnb=10.0,
        gas_price_gwei=5.0,
    )


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    """Isolasi cwd (logs/) dan konfigurasi; kembalikan path db."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_settings", _fake_settings)
    return tmp_path / "t.db"


def _insert_pair(conn) -> None:
    store.upsert_pair(
        conn,
        address=PAIR,
        chain="bsc",
        token=TOKEN,
        wbnb=WBNB,
        reserve_wbnb=50.0,
        reserve_token=10**21,
        token_is_token0=True,
    )


# ── umum ─────────────────────────────────────────────────────────────────────


def test_help_lists_commands():
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    for name in ("crawl", "screen", "analyze", "validate", "plan", "report"):
        assert name in result.output


def test_bad_chain_rejected(fresh_db):
    result = runner.invoke(cli.app, ["crawl", "--chain", "sol", "--db", str(fresh_db)])
    assert result.exit_code != 0


# ── crawl ────────────────────────────────────────────────────────────────────


def test_crawl_stores_candidates(fresh_db, monkeypatch):
    monkeypatch.setattr(
        cli,
        "collect_candidates",
        lambda *a, **k: [
            Candidate(
                chain="bsc",
                token=TOKEN,
                pair=None,
                symbol="V",
                decimals=18,
                liquidity_usd=100.0,
                volume_24h_usd=1.0,
            ),
            Candidate(
                chain="bsc",
                token=OTHER,
                pair=PAIR,
                symbol="W",
                decimals=9,
                liquidity_usd=50.0,
                volume_24h_usd=0.5,
            ),
        ],
    )
    result = runner.invoke(cli.app, ["crawl", "--db", str(fresh_db)])
    assert result.exit_code == 0, result.output
    conn = store.connect(fresh_db)
    rows = store.list_tokens(conn)
    assert len(rows) == 2
    symbols = {row["symbol"] for row in rows}
    assert symbols == {"V", "W"}


# ── screen ───────────────────────────────────────────────────────────────────


def test_screen_updates_pair_from_chain(fresh_db, monkeypatch):
    conn = store.connect(fresh_db)
    store.migrate_v2(conn)
    _insert_pair(conn)

    monkeypatch.setattr(cli, "liquidity_connect", lambda url: None)

    def fake_read_pair(w3, *, pair, token, wbnb, chain):
        return Pair(
            address=pair,
            chain=chain,
            token=token,
            wbnb=wbnb,
            reserve_wbnb=42.0,
            reserve_token=10**21,
            token_is_token0=True,
            desync_bps=12.5,
        )

    monkeypatch.setattr(cli.pancakeswap, "read_pair", fake_read_pair)
    result = runner.invoke(cli.app, ["screen", "--db", str(fresh_db)])
    assert result.exit_code == 0, result.output

    row = store.get_pair(conn, PAIR)
    assert row["reserve_wbnb"] == 42.0
    assert row["desync_bps"] == 12.5


# ── analyze ──────────────────────────────────────────────────────────────────


def test_analyze_stores_finding(fresh_db, monkeypatch):
    conn = store.connect(fresh_db)
    store.migrate_v2(conn)
    store.upsert_token(conn, address=TOKEN, chain="bsc", symbol="V", decimals=18)

    monkeypatch.setattr(
        cli,
        "fetch_source",
        lambda chain, address: SourceResult(
            verified=True, source_code="pragma solidity 0.8.19;", abi="[]",
            contract_name="A", multi_file=False,
        ),
    )
    monkeypatch.setattr(
        cli,
        "run_detectors",
        lambda path, names: [
            StaticFinding(
                rule="reflection-unit-mismatch",
                severity="high",
                location="A.burn",
                evidence={"writes_r_owned": True},
            )
        ],
    )
    result = runner.invoke(cli.app, ["analyze", "--db", str(fresh_db)])
    assert result.exit_code == 0, result.output
    findings = store.list_findings(conn)
    assert len(findings) == 1
    assert findings[0]["rule"] == "reflection-unit-mismatch"


def test_analyze_rejects_unknown_rule(fresh_db):
    result = runner.invoke(
        cli.app, ["analyze", "--rules", "bogus", "--db", str(fresh_db)]
    )
    assert result.exit_code != 0


# ── validate ─────────────────────────────────────────────────────────────────


def test_validate_single_token(fresh_db, monkeypatch):
    conn = store.connect(fresh_db)
    store.migrate_v2(conn)
    _insert_pair(conn)

    proof = ExploitProof(
        token=TOKEN, pair=PAIR, chain="bsc", block=5, passed=True,
        burn_variant=0, wbnb_received_wei=100,
    )
    captured: dict = {}

    def fake_run_fork_test(*args, **kwargs):
        captured.update(kwargs)
        return proof

    monkeypatch.setattr(cli, "run_fork_test", fake_run_fork_test)
    result = runner.invoke(
        cli.app,
        ["validate", "--token", TOKEN, "--block", "5", "--burn-variant", "0",
         "--db", str(fresh_db)],
    )
    assert result.exit_code == 0, result.output
    assert "[PASS]" in result.output
    assert captured["block"] == 5 and captured["burn_variant"] == 0
    assert captured["pair"] == PAIR
    exploits = store.list_exploits(conn)
    assert len(exploits) == 1 and exploits[0]["passed"] == 1


def test_validate_requires_pair_row(fresh_db):
    result = runner.invoke(
        cli.app,
        ["validate", "--token", TOKEN, "--block", "5", "--burn-variant", "0",
         "--db", str(fresh_db)],
    )
    assert result.exit_code != 0


# ── plan ─────────────────────────────────────────────────────────────────────


def _insert_passed_exploit(conn) -> None:
    store.add_exploit(
        conn,
        ExploitProof(
            token=TOKEN, pair=PAIR, chain="bsc", block=5, passed=True,
            burn_variant=0, burn1_amount=999, burn2_amount=123,
            wbnb_received_wei=100, profit_ratio_vs_reserve=0.99,
        ),
    )


def test_plan_renders_json(fresh_db, monkeypatch):
    conn = store.connect(fresh_db)
    store.migrate_v2(conn)
    _insert_pair(conn)
    _insert_passed_exploit(conn)

    plan_obj = ExecutionPlan(
        token=TOKEN, pair=PAIR, wbnb=WBNB, chain="bsc", executor=cli.ZERO_ADDRESS,
        burn_variant=0, burn1_amount=999, burn2_amount=123, wbnb_out_wei=100,
        swap_direction="token0",
    )
    monkeypatch.setattr(cli, "build_plan", lambda *a, **k: plan_obj)
    result = runner.invoke(cli.app, ["plan", TOKEN, "--db", str(fresh_db)])
    assert result.exit_code == 0, result.output
    assert '"calls"' in result.output
    parsed = json.loads(result.output)
    assert parsed["fork_passed"] is True
    assert parsed["burn2_amount"] == 123


def test_plan_without_burn2_fails_clearly(fresh_db, monkeypatch):
    conn = store.connect(fresh_db)
    store.migrate_v2(conn)
    _insert_pair(conn)

    def no_source(chain, token):
        raise PlanError("source tidak terverifikasi")

    monkeypatch.setattr(cli, "burn_variant_from_source", no_source)
    result = runner.invoke(cli.app, ["plan", TOKEN, "--db", str(fresh_db)])
    assert result.exit_code != 0


def test_plan_rejects_bad_executor(fresh_db, monkeypatch):
    conn = store.connect(fresh_db)
    store.migrate_v2(conn)
    _insert_pair(conn)
    result = runner.invoke(
        cli.app, ["plan", TOKEN, "--executor", "0x1234", "--db", str(fresh_db)]
    )
    assert result.exit_code != 0


# ── report ───────────────────────────────────────────────────────────────────


def test_report_json(fresh_db):
    conn = store.connect(fresh_db)
    store.migrate_v2(conn)
    _insert_passed_exploit(conn)
    result = runner.invoke(cli.app, ["report", "--format", "json", "--db", str(fresh_db)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert len(payload) == 1 and payload[0]["token"] == TOKEN


def test_report_markdown(fresh_db):
    conn = store.connect(fresh_db)
    store.migrate_v2(conn)
    _insert_passed_exploit(conn)
    result = runner.invoke(cli.app, ["report", "--format", "md", "--db", str(fresh_db)])
    assert result.exit_code == 0, result.output
    assert TOKEN in result.output


def test_report_rejects_bad_format(fresh_db):
    result = runner.invoke(cli.app, ["report", "--format", "csv", "--db", str(fresh_db)])
    assert result.exit_code != 0
