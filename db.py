"""Akses SQLite: schema v2, migrasi idempoten, dan CRUD sederhana.

Aturan modul:

- Modul ini tidak mengimpor `reflscan.config`, jadi test tidak butuh .env: path
  database selalu argumen pemanggil.
- Alamat dinormalisasi ke huruf kecil; BIGINT (uint256) disimpan sebagai TEXT
  karena SQLite INTEGER hanya 64-bit dan nilai reserve/burn bisa jauh di atasnya.
- Setiap fungsi tulis (`upsert_*`, `add_*`) membuka transaksinya sendiri sehingga
  idempoten dan aman dipanggil ulang.
- `upsert_pair` memakai COALESCE: baris hasil `crawl` (reserve NULL) tidak menghapus
  hasil `screen` yang sudah terukur.
- `migrate_v2()` hanya menambah kolom yang belum ada. SQLite tidak punya
  "ALTER COLUMN", dan `ALTER TABLE ADD COLUMN` melarang PRIMARY KEY/UNIQUE/ekspresi
  default (diverifikasi di https://www.sqlite.org/lang_altertable.html), jadi semua
  kolom baru nullable tanpa default — bentuk yang diizinkan.
"""

import json
import re
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reflscan.models import ExploitProof

SCHEMA = """
CREATE TABLE IF NOT EXISTS tokens(
  address TEXT PRIMARY KEY, chain TEXT, symbol TEXT, decimals INTEGER,
  liquidity_bnb REAL, source_verified INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS pairs(
  address TEXT PRIMARY KEY, chain TEXT, token TEXT, wbnb TEXT,
  reserve_wbnb REAL, reserve_token TEXT, token_is_token0 INTEGER,
  desync_bps REAL, lp_burn_bps INTEGER, swap_count INTEGER, tax_bps INTEGER,
  owner_renounced INTEGER, updated_at TEXT);
CREATE TABLE IF NOT EXISTS findings(
  id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT, pair TEXT,
  rule TEXT, severity TEXT, evidence_json TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS exploits(
  id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT, pair TEXT, chain TEXT,
  block INTEGER, passed INTEGER, failure_reason TEXT,
  pair_excluded INTEGER, burn1_amount TEXT, burn2_amount TEXT,
  burn_variant INTEGER, inflation_factor REAL,
  wbnb_received_wei TEXT, profit_ratio_vs_reserve REAL,
  pair_poisoned INTEGER, pair_balance_wei TEXT, reserve_token_wei TEXT,
  reserve_wbnb_wei TEXT, token_is_token0 INTEGER, inflated_pair_balance TEXT,
  amount0_in_verified TEXT, swap_direction TEXT, stdout_path TEXT,
  gas_used INTEGER, gas_cost_wei TEXT, net_profit_wei TEXT,
  slippage_bps INTEGER, remaining_liquidity_bps INTEGER, created_at TEXT);
"""

# Kolom yang ditambahkan v2 pada database lama (v1). Urutan dict = urutan ALTER.
V2_COLUMNS: dict[str, dict[str, str]] = {
    "pairs": {
        "reserve_token": "TEXT",
        "token_is_token0": "INTEGER",
        "desync_bps": "REAL",
        "lp_burn_bps": "INTEGER",
        "swap_count": "INTEGER",
        "tax_bps": "INTEGER",
        "owner_renounced": "INTEGER",
    },
    "findings": {
        "rule": "TEXT",
        "severity": "TEXT",
        "evidence_json": "TEXT",
    },
    "exploits": {
        "token": "TEXT",
        "pair": "TEXT",
        "chain": "TEXT",
        "block": "INTEGER",
        "failure_reason": "TEXT",
        "pair_excluded": "INTEGER",
        "burn1_amount": "TEXT",
        "burn2_amount": "TEXT",
        "burn_variant": "INTEGER",
        "inflation_factor": "REAL",
        "wbnb_received_wei": "TEXT",
        "profit_ratio_vs_reserve": "REAL",
        "pair_poisoned": "INTEGER",
        "pair_balance_wei": "TEXT",
        "reserve_token_wei": "TEXT",
        "reserve_wbnb_wei": "TEXT",
        "token_is_token0": "INTEGER",
        "inflated_pair_balance": "TEXT",
        "amount0_in_verified": "TEXT",
        "swap_direction": "TEXT",
        "gas_used": "INTEGER",
        "gas_cost_wei": "TEXT",
        "net_profit_wei": "TEXT",
        "slippage_bps": "INTEGER",
        "remaining_liquidity_bps": "INTEGER",
    },
}

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Kolom `exploits` yang ditulis `add_exploit`, berurutan sama dengan `values` di sana.
# Satu sumber kebenaran: jumlah placeholder diturunkan dari tuple ini.
EXPLOIT_INSERT_COLUMNS: tuple[str, ...] = (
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
    "pair_balance_wei",
    "reserve_token_wei",
    "reserve_wbnb_wei",
    "token_is_token0",
    "inflated_pair_balance",
    "amount0_in_verified",
    "swap_direction",
    "stdout_path",
    "gas_used",
    "gas_cost_wei",
    "net_profit_wei",
    "slippage_bps",
    "remaining_liquidity_bps",
    "created_at",
)


def utc_now() -> str:
    """Timestamp ISO-8601 UTC untuk kolom created_at / updated_at."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize(address: str) -> str:
    return address.lower()


def connect(path: str | Path) -> sqlite3.Connection:
    """Buka koneksi SQLite dengan row factory berbasis nama kolom."""
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Buat seluruh tabel v2 jika belum ada. Aman dijalankan berulang."""
    conn.executescript(SCHEMA)
    conn.commit()


def column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    """Nama kolom sebuah tabel lewat `PRAGMA table_info`."""
    if not _IDENTIFIER_RE.match(table):
        raise ValueError(f"nama tabel tidak valid: {table!r}")
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(row["name"]) for row in rows}


def migrate_v2(conn: sqlite3.Connection) -> list[str]:
    """Tambahkan kolom v2 yang belum ada; kembalikan daftar "tabel.kolom"."""
    init_db(conn)
    added: list[str] = []

    with transaction(conn):
        for table in V2_COLUMNS:
            existing = column_names(conn, table)
            for name, sql_type in V2_COLUMNS[table].items():
                if name in existing:
                    continue
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
                added.append(f"{table}.{name}")

    return added


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Commit bila blok selesai, rollback bila ada exception."""
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    else:
        conn.commit()


def _lastrowid(cur: sqlite3.Cursor) -> int:
    rowid = cur.lastrowid
    if rowid is None:  # pragma: no cover - INSERT selalu mengisi lastrowid
        raise RuntimeError("INSERT tidak menghasilkan rowid")
    return rowid


# ── tokens ────────────────────────────────────────────────────────────────────


def upsert_token(
    conn: sqlite3.Connection,
    *,
    address: str,
    chain: str,
    symbol: str | None = None,
    decimals: int | None = None,
    liquidity_bnb: float | None = None,
    source_verified: bool | None = None,
) -> None:
    """Simpan token; nilai yang tidak diberikan (None) tidak menimpa nilai lama."""
    verified = None if source_verified is None else int(source_verified)
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO tokens(address, chain, symbol, decimals, liquidity_bnb,
                               source_verified, created_at)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(address) DO UPDATE SET
                chain = excluded.chain,
                symbol = COALESCE(excluded.symbol, tokens.symbol),
                decimals = COALESCE(excluded.decimals, tokens.decimals),
                liquidity_bnb = COALESCE(excluded.liquidity_bnb, tokens.liquidity_bnb),
                source_verified = COALESCE(excluded.source_verified,
                                           tokens.source_verified)
            """,
            (
                normalize(address),
                chain,
                symbol,
                decimals,
                liquidity_bnb,
                verified,
                utc_now(),
            ),
        )


def get_token(conn: sqlite3.Connection, address: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM tokens WHERE address = ?", (normalize(address),)
    ).fetchone()


def list_tokens(
    conn: sqlite3.Connection,
    *,
    chain: str | None = None,
    min_liquidity: float | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    """Daftar token, likuiditas terbesar dulu; token tanpa likuiditas di akhir."""
    sql = "SELECT * FROM tokens"
    where: list[str] = []
    params: list[Any] = []
    if chain is not None:
        where.append("chain = ?")
        params.append(chain)
    if min_liquidity is not None:
        where.append("liquidity_bnb >= ?")
        params.append(min_liquidity)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY liquidity_bnb DESC, address"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


# ── pairs ─────────────────────────────────────────────────────────────────────


def upsert_pair(
    conn: sqlite3.Connection,
    *,
    address: str,
    chain: str,
    token: str,
    wbnb: str,
    reserve_wbnb: float | None = None,
    reserve_token: int | None = None,
    token_is_token0: bool | None = None,
    desync_bps: float | None = None,
    lp_burn_bps: int | None = None,
    swap_count: int | None = None,
    tax_bps: int | None = None,
    owner_renounced: bool | None = None,
) -> None:
    """Simpan pair; semua kolom ukur memakai COALESCE supaya crawl tidak menghapus screen."""
    with transaction(conn):
        conn.execute(
            """
            INSERT INTO pairs(address, chain, token, wbnb, reserve_wbnb, reserve_token,
                              token_is_token0, desync_bps, lp_burn_bps, swap_count,
                              tax_bps, owner_renounced, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(address) DO UPDATE SET
                chain = excluded.chain,
                token = excluded.token,
                wbnb = excluded.wbnb,
                reserve_wbnb = COALESCE(excluded.reserve_wbnb, pairs.reserve_wbnb),
                reserve_token = COALESCE(excluded.reserve_token, pairs.reserve_token),
                token_is_token0 = COALESCE(excluded.token_is_token0,
                                           pairs.token_is_token0),
                desync_bps = COALESCE(excluded.desync_bps, pairs.desync_bps),
                lp_burn_bps = COALESCE(excluded.lp_burn_bps, pairs.lp_burn_bps),
                swap_count = COALESCE(excluded.swap_count, pairs.swap_count),
                tax_bps = COALESCE(excluded.tax_bps, pairs.tax_bps),
                owner_renounced = COALESCE(excluded.owner_renounced,
                                           pairs.owner_renounced),
                updated_at = excluded.updated_at
            """,
            (
                normalize(address),
                chain,
                normalize(token),
                normalize(wbnb),
                reserve_wbnb,
                None if reserve_token is None else str(reserve_token),
                None if token_is_token0 is None else int(token_is_token0),
                desync_bps,
                lp_burn_bps,
                swap_count,
                tax_bps,
                None if owner_renounced is None else int(owner_renounced),
                utc_now(),
            ),
        )


def get_pair(conn: sqlite3.Connection, address: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM pairs WHERE address = ?", (normalize(address),)
    ).fetchone()


def list_pairs(
    conn: sqlite3.Connection,
    *,
    chain: str | None = None,
    min_reserve: float | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    """Daftar pair, reserve wrapped terbesar dulu — urutan ini yang dipakai validate.

    `min_reserve` default None supaya baris hasil crawl (reserve NULL) tetap terlihat
    oleh screen; validate mengirim ambang dari Settings.
    """
    sql = "SELECT * FROM pairs"
    where: list[str] = []
    params: list[Any] = []
    if chain is not None:
        where.append("chain = ?")
        params.append(chain)
    if min_reserve is not None:
        where.append("reserve_wbnb >= ?")
        params.append(min_reserve)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY reserve_wbnb DESC, address"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


# ── findings ──────────────────────────────────────────────────────────────────


def add_finding(
    conn: sqlite3.Connection,
    *,
    token: str,
    rule: str,
    severity: str,
    evidence: Mapping[str, Any],
    pair: str | None = None,
) -> int:
    """Simpan satu finding detektor statis; evidence diserialisasi ke JSON."""
    with transaction(conn):
        cur = conn.execute(
            """
            INSERT INTO findings(token, pair, rule, severity, evidence_json, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (
                normalize(token),
                None if pair is None else normalize(pair),
                rule,
                severity,
                json.dumps(evidence, ensure_ascii=False, sort_keys=True),
                utc_now(),
            ),
        )
        return _lastrowid(cur)


def list_findings(
    conn: sqlite3.Connection,
    *,
    rule: str | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM findings"
    params: list[Any] = []
    if rule is not None:
        sql += " WHERE rule = ?"
        params.append(rule)
    sql += " ORDER BY id"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


# ── exploits ──────────────────────────────────────────────────────────────────


def add_exploit(conn: sqlite3.Connection, proof: ExploitProof) -> int:
    """Simpan satu ExploitProof. `passed` hanya datang dari fork/runner.py."""
    values = (
        normalize(proof.token),
        normalize(proof.pair),
        proof.chain,
        proof.block,
        int(proof.passed),
        proof.failure_reason,
        int(proof.pair_excluded),
        _int_to_text(proof.burn1_amount),
        _int_to_text(proof.burn2_amount),
        proof.burn_variant,
        proof.inflation_factor,
        _int_to_text(proof.wbnb_received_wei),
        proof.profit_ratio_vs_reserve,
        int(proof.pair_poisoned),
        _int_to_text(proof.pair_balance_wei),
        _int_to_text(proof.reserve_token_wei),
        _int_to_text(proof.reserve_wbnb_wei),
        int(proof.token_is_token0),
        _int_to_text(proof.inflated_pair_balance),
        _int_to_text(proof.amount0_in_verified),
        proof.swap_direction,
        proof.stdout_path,
        proof.gas_used,
        _int_to_text(proof.gas_cost_wei),
        _int_to_text(proof.net_profit_wei),
        proof.slippage_bps,
        proof.remaining_liquidity_bps,
        utc_now(),
    )
    columns = ", ".join(EXPLOIT_INSERT_COLUMNS)
    placeholders = ", ".join("?" * len(EXPLOIT_INSERT_COLUMNS))
    with transaction(conn):
        cur = conn.execute(
            f"INSERT INTO exploits({columns}) VALUES({placeholders})", values
        )
        return _lastrowid(cur)


def list_exploits(
    conn: sqlite3.Connection,
    *,
    passed: bool | None = None,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM exploits"
    params: list[Any] = []
    if passed is not None:
        sql += " WHERE passed = ?"
        params.append(int(passed))
    sql += " ORDER BY id"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    return conn.execute(sql, params).fetchall()


def _int_to_text(value: int | None) -> str | None:
    return None if value is None else str(value)