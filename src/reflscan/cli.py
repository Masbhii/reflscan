"""Titik masuk `reflscan`: seluruh subperintah pipeline, sekali-jalan dan idempoten.

Setiap perintah menulis ke SQLite dan `logs/`. Tidak ada perintah yang menandatangani
atau mengirim transaksi: `plan` berhenti di calldata + simulasi `eth_call` read-only.
Konfigurasi dibaca malas (`_settings`) supaya `reflscan --help` tidak menuntut .env.

Tidak ada API key yang wajib:

- kandidat: `crawl` mengeumerasi `allPairs()` factory (tanpa key),
- source: Sourcify -> Blockscout -> Etherscan (dua pertama tanpa key),
- RPC: pool endpoint publik dengan failover.
"""

import json
from pathlib import Path
from typing import cast

import typer

from reflscan import db as store
from reflscan.crawler import birdeye, onchain, sources
from reflscan.crawler.dedupe import collect_candidates
from reflscan.fork.generator import ADDRESS_RE
from reflscan.fork.runner import ForkRunError, run_fork_test
from reflscan.liquidity import connect as liquidity_connect
from reflscan.liquidity import factory_and_wrapped as liquidity_factory
from reflscan.liquidity import find_pair as liquidity_find_pair
from reflscan.liquidity import pancakeswap
from reflscan.liquidity import wrapped_for as liquidity_wrapped
from reflscan.log_utils import attach_command_log, get_logger
from reflscan.models import Chain, ExploitProof
from reflscan.plan.builder import PlanError, build_plan, burn_variant_from_source
from reflscan.report.builder import render_markdown
from reflscan.screen import deadness
from reflscan.static_analysis.slither_runner import run_detectors

app = typer.Typer(no_args_is_help=True)

RULES = {
    "unit_mismatch": "reflection-unit-mismatch",
    "burn_pair_inflation": "reflection-burn-pair-inflation",
}
GATE_RULE = "reflection-burn-pair-inflation"
ZERO_ADDRESS = "0x" + "00" * 20
log = get_logger("reflscan.cli")


@app.callback()
def main() -> None:
    """Pemindai kerentanan token reflection EVM (BSC & Ethereum)."""


# ── util ─────────────────────────────────────────────────────────────────────


def _settings():
    """Baca Settings saat perintah berjalan, bukan saat modul diimpor."""
    from reflscan.config import load_settings

    return load_settings()


def _chain(value: str) -> Chain:
    if value not in ("bsc", "eth"):
        raise typer.BadParameter(f"chain harus 'bsc' atau 'eth', bukan {value!r}")
    return cast(Chain, value)


def _open_db(path: Path):
    conn = store.connect(path)
    store.migrate_v2(conn)
    return conn


def _rpc_url(chain: str) -> str | None:
    """RPC dari .env, atau None supaya pool endpoint publik yang dipakai."""
    settings = _settings()
    return settings.bsc_rpc_url if chain == "bsc" else settings.eth_rpc_url


def _pair_for_token(conn, chain: str, token: str):
    """Pair dengan reserve terbesar untuk token ini."""
    want = store.normalize(token)
    best = None
    for row in store.list_pairs(conn, chain=chain):
        if row["token"] != want:
            continue
        if best is None or (row["reserve_wbnb"] or 0) > (best["reserve_wbnb"] or 0):
            best = row
    return best


def _variant_from_source(chain: Chain, token: str) -> int:
    try:
        return burn_variant_from_source(chain, token)
    except PlanError as exc:
        raise typer.BadParameter(str(exc)) from None


def _burn_variant_for(conn, chain: str, token: str, override: int | None) -> int:
    """Varian burn: argumen > bukti fork terakhir > finding > ABI explorer."""
    if override is not None:
        if override not in (0, 1):
            raise typer.BadParameter("--burn-variant harus 0 atau 1")
        return override
    want = store.normalize(token)
    for row in reversed(store.list_exploits(conn)):
        if row["token"] == want and row["burn_variant"] is not None:
            return int(row["burn_variant"])
    for finding in reversed(store.list_findings(conn)):
        if finding["token"] != want:
            continue
        sigs = json.loads(finding["evidence_json"] or "{}").get("burn_signatures") or []
        if "burn(address,uint256)" in sigs:
            return 0
        if "burn(uint256)" in sigs:
            return 1
    return _variant_from_source(cast(Chain, chain), token)


def _variants_for(conn, chain: str, token: str, override: int | None) -> list[int]:
    """Varian yang dicoba berurutan: override, atau 0 lalu 1 bila tak bisa disimpulkan."""
    if override is not None:
        return [override]
    try:
        return [_burn_variant_for(conn, chain, token, None)]
    except typer.BadParameter:
        return [0, 1]


def _latest_block(chain: str) -> int:
    return int(liquidity_connect(_rpc_url(chain), cast(Chain, chain)).eth.block_number)


def _cached_source(chain: str, address: str) -> str | None:
    path = Path("logs") / "sources" / chain / f"{store.normalize(address)}.sol"
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _other_side(w3, chain: str, pair: str) -> str | None:
    """Sisi non-wrapped pair; None bila pair tidak memuat wrapped chain ini."""
    wrapped = liquidity_wrapped(cast(Chain, chain)).lower()
    contract = w3.eth.contract(
        address=pancakeswap.checksum(pair), abi=pancakeswap.PAIR_ABI
    )
    try:
        token0 = str(contract.functions.token0().call()).lower()
        token1 = str(contract.functions.token1().call()).lower()
    except Exception:
        return None
    if wrapped == token0:
        return token1
    if wrapped == token1:
        return token0
    return None  # pair tanpa wrapped: dibuang, reserve-nya bukan reserve wrapped


def _no_birdeye(*_args, **_kwargs):
    raise birdeye.NotConfigured("dilewati: --source dexscreener")


def _proof_from_row(row) -> ExploitProof:
    """Susun `ExploitProof` dari satu baris tabel exploits (untuk report md)."""

    def to_int(column: str) -> int | None:
        value = row[column]
        return None if value is None else int(value)

    stdout = ""
    if row["stdout_path"]:
        try:
            stdout = Path(row["stdout_path"]).read_text(encoding="utf-8")
        except OSError:
            stdout = ""

    return ExploitProof(
        token=row["token"],
        pair=row["pair"],
        chain=row["chain"],
        block=int(row["block"]),
        passed=bool(row["passed"]),
        failure_reason=row["failure_reason"],
        pair_excluded=bool(row["pair_excluded"]),
        pair_balance_wei=to_int("pair_balance_wei") or 0,
        reserve_token_wei=to_int("reserve_token_wei") or 0,
        reserve_wbnb_wei=to_int("reserve_wbnb_wei") or 0,
        token_is_token0=bool(row["token_is_token0"]),
        burn1_amount=to_int("burn1_amount"),
        pair_balance_after_burn1=to_int("pair_balance_after_burn1"),
        burn2_amount=to_int("burn2_amount"),
        burn_variant=to_int("burn_variant"),
        inflated_pair_balance=to_int("inflated_pair_balance"),
        inflation_factor=row["inflation_factor"],
        amount0_in_verified=to_int("amount0_in_verified"),
        wbnb_received_wei=to_int("wbnb_received_wei"),
        profit_ratio_vs_reserve=row["profit_ratio_vs_reserve"],
        pair_poisoned=bool(row["pair_poisoned"]),
        swap_direction=row["swap_direction"],
        gas_used=to_int("gas_used"),
        gas_cost_wei=to_int("gas_cost_wei"),
        net_profit_wei=to_int("net_profit_wei"),
        slippage_bps=to_int("slippage_bps"),
        remaining_liquidity_bps=to_int("remaining_liquidity_bps"),
        stdout=stdout,
        stdout_path=row["stdout_path"] or "",
    )


# ── perintah ─────────────────────────────────────────────────────────────────


@app.command()
def crawl(
    chain: str = typer.Option("bsc", "--chain"),
    source: str = typer.Option("auto", "--source"),  # auto|onchain|birdeye|dexscreener
    from_index: int = typer.Option(0, "--from-index"),
    limit: int = typer.Option(500, "--limit"),
    addresses: str | None = typer.Option(None, "--addresses"),
    min_liquidity: float | None = typer.Option(None, "--min-liquidity"),
    db: Path = typer.Option(Path("reflscan.db"), "--db"),
) -> None:
    """Kumpulkan kandidat. `onchain` tidak butuh API key sama sekali."""
    attach_command_log("crawl")
    c = _chain(chain)
    if source not in ("auto", "onchain", "birdeye", "dexscreener"):
        raise typer.BadParameter(
            "--source harus auto, onchain, birdeye, atau dexscreener"
        )
    settings = _settings()
    conn = _open_db(db)
    floor = settings.min_liquidity_usd if min_liquidity is None else min_liquidity

    if addresses:
        seeded = [a.strip().lower() for a in addresses.split(",") if a.strip()]
        for address in seeded:
            store.upsert_token(conn, address=address, chain=c)
        typer.echo(f"{len(seeded)} alamat dari --addresses tersimpan")
        return

    if source in ("auto", "onchain"):
        w3 = liquidity_connect(_rpc_url(c), c)
        count = 0
        for _index, pair in onchain.iter_pairs(w3, c, start=from_index, limit=limit):
            token = _other_side(w3, c, pair)
            if token is None:
                continue
            store.upsert_token(conn, address=token, chain=c)
            store.upsert_pair(
                conn,
                address=pair,
                chain=c,
                token=token,
                wbnb=liquidity_wrapped(c),
                reserve_wbnb=None,
                reserve_token=None,
                token_is_token0=None,
            )
            count += 1
        typer.echo(f"onchain: {count} pair dari indeks {from_index}")
        if source == "onchain":
            return

    candidates = collect_candidates(
        c,
        min_liquidity_usd=floor,
        max_candidates=limit,
        max_volume_usd=settings.max_volume_usd,
        birdeye_fetch=_no_birdeye if source == "dexscreener" else birdeye.fetch_token_list,
    )
    for item in candidates:
        store.upsert_token(
            conn,
            address=item.token,
            chain=item.chain,
            symbol=item.symbol,
            decimals=item.decimals,
        )
    typer.echo(f"{len(candidates)} kandidat dari agregator")


@app.command()
def screen(
    min_reserve: float | None = typer.Option(None, "--min-reserve"),
    window: int = typer.Option(2000, "--window"),
    limit: int = typer.Option(500, "--limit"),
    chain: str = typer.Option("bsc", "--chain"),
    db: Path = typer.Option(Path("reflscan.db"), "--db"),
) -> None:
    """Resolve pair tiap token dari factory, baca reserve, saring token mati.

    Urutan kerja: getPair -> read_pair (reserve, desync) -> metrik deadness on-chain.
    Semua pair yang terbaca disimpan; yang lolos filter dihitung terpisah.
    """
    attach_command_log("screen")
    c = _chain(chain)
    settings = _settings()
    threshold = settings.reserve_floor(c) if min_reserve is None else min_reserve
    w3 = liquidity_connect(_rpc_url(c), c)
    conn = _open_db(db)
    head = int(w3.eth.block_number)
    wrapped = liquidity_wrapped(c)

    resolved = kept = 0
    for row in store.list_tokens(conn, chain=c, limit=limit):
        token = row["address"]
        try:
            pair = liquidity_find_pair(w3, c, token)
        except Exception as exc:
            log.warning("%s: getPair gagal: %s", token, exc)
            continue
        if pair is None:
            continue
        resolved += 1
        try:
            model = pancakeswap.read_pair(
                w3, pair=pair, token=token, wbnb=wrapped, chain=c
            )
        except Exception as exc:
            log.warning("%s: pair %s tidak bisa dibaca: %s", token, pair, exc)
            continue

        burned = deadness.lp_burn_bps(w3, pair)
        swaps = deadness.swap_count(w3, pair, head, window)
        source = _cached_source(c, token)
        if source is None:
            try:
                fetched = sources.fetch_any(c, token)
                source = fetched.source_code
                (Path("logs") / "sources" / c).mkdir(parents=True, exist_ok=True)
                (Path("logs") / "sources" / c / f"{token}.sol").write_text(
                    source, encoding="utf-8"
                )
            except sources.AllProvidersFailed:
                source = None
        tax = deadness.tax_bps(w3, token, source)
        owner = deadness.owner_state(w3, token)

        store.upsert_pair(
            conn,
            address=model.address,
            chain=c,
            token=model.token,
            wbnb=model.wbnb,
            reserve_wbnb=model.reserve_wbnb,
            reserve_token=model.reserve_token,
            token_is_token0=model.token_is_token0,
            desync_bps=model.desync_bps,
            lp_burn_bps=burned,
            swap_count=swaps,
            tax_bps=tax,
            owner_renounced=owner["renounced"],
        )
        if model.reserve_wbnb < threshold:
            continue

        ok, reason = deadness.is_dead(
            swap_count_value=swaps,
            tax_bps_value=tax,
            lp_burn_bps_value=burned,
            owner=owner,
            cfg=settings,
        )
        if not ok:
            log.info("%s disaring: %s", token, reason)
            continue
        kept += 1

    typer.echo(
        f"{resolved} pair ditemukan, {kept} lolos screen (ambang reserve {threshold})"
    )


@app.command()
def analyze(
    rules: str = typer.Option("unit_mismatch,burn_pair_inflation", "--rules"),
    chain: str = typer.Option("bsc", "--chain"),
    limit: int = typer.Option(200, "--limit"),
    prefer: str = typer.Option("sourcify", "--prefer"),
    db: Path = typer.Option(Path("reflscan.db"), "--db"),
) -> None:
    """Ambil source (Sourcify/Blockscout/Etherscan) lalu jalankan detector."""
    attach_command_log("analyze")
    c = _chain(chain)
    if prefer not in sources.PROVIDERS:
        raise typer.BadParameter(f"--prefer harus salah satu {sources.PROVIDERS}")
    names = [part.strip() for part in rules.split(",") if part.strip()]
    unknown = [name for name in names if name not in RULES]
    if unknown:
        raise typer.BadParameter(f"rule tidak dikenal: {unknown}; pilih {sorted(RULES)}")
    detectors = [RULES[name] for name in names]

    conn = _open_db(db)
    settings = _settings()
    sources_dir = Path("logs") / "sources" / c
    sources_dir.mkdir(parents=True, exist_ok=True)

    seen: set[str] = set()
    total = 0
    for row in store.list_pairs(conn, chain=c, min_reserve=settings.reserve_floor(c)):
        address = row["token"]
        if address in seen:
            continue
        seen.add(address)
        if len(seen) > limit:
            break

        path = sources_dir / f"{address}.sol"
        if path.exists():
            text = path.read_text(encoding="utf-8")
        else:
            try:
                fetched = sources.fetch_any(c, address, prefer=prefer)
            except sources.AllProvidersFailed as exc:
                log.warning("%s", exc)
                continue
            text = fetched.source_code
            path.write_text(text, encoding="utf-8")
            store.upsert_token(conn, address=address, chain=c, source_verified=True)

        try:
            findings = run_detectors(path, detectors)
        except Exception as exc:
            log.warning("%s: detector gagal: %s", address, exc)
            continue
        for finding in findings:
            store.add_finding(
                conn,
                token=address,
                pair=row["address"],
                rule=finding.rule,
                severity=finding.severity,
                evidence={**finding.evidence, "burn_signatures": finding.burn_signatures},
            )
        total += len(findings)
        typer.echo(f"{address}: {len(findings)} finding")

    typer.echo(f"total {total} finding pada {len(seen)} token")


@app.command()
def validate(
    max: int = typer.Option(5, "--max"),
    token: str | None = typer.Option(None, "--token"),
    block: int | None = typer.Option(None, "--block"),
    burn_variant: int | None = typer.Option(None, "--burn-variant"),
    forge: str = typer.Option("forge", "--forge"),
    chain: str = typer.Option("bsc", "--chain"),
    db: Path = typer.Option(Path("reflscan.db"), "--db"),
) -> None:
    """Buktikan exploit di fork. Satu blok dipakai untuk SEMUA target dalam batch."""
    attach_command_log("validate")
    c = _chain(chain)
    settings = _settings()
    conn = _open_db(db)

    if token is not None:
        row = _pair_for_token(conn, c, token)
        if row is None:
            raise typer.BadParameter(f"pair {token} belum ada; jalankan screen dulu")
        targets = [
            {"token": store.normalize(token), "pair": row["address"], "wbnb": row["wbnb"]}
        ]
    else:
        targets = _batch_targets(conn, c, max, settings.reserve_floor(c))
    if not targets:
        typer.echo("tidak ada target lolos gate; jalankan analyze dulu")
        return

    rpc = _rpc_url(c)
    head = _latest_block(c)
    shared_block = block if block is not None else head
    if shared_block > head:
        raise typer.BadParameter(f"blok {shared_block} melewati head {head}")
    typer.echo(f"fork pada blok {shared_block} untuk {len(targets)} target")

    proofs = []
    for target in targets:
        proof = None
        for variant in _variants_for(conn, c, target["token"], burn_variant):
            try:
                candidate = run_fork_test(
                    c,
                    token=target["token"],
                    pair=target["pair"],
                    wbnb=target["wbnb"],
                    block=shared_block,
                    burn_variant=variant,
                    rpc_url=rpc,
                    gas_price_gwei=settings.gas_price_gwei,
                    forge=forge,
                )
            except ForkRunError as exc:
                typer.echo(f"[SKIP] {target['token']}: {exc}")
                proof = None
                break
            proof = candidate
            if candidate.passed or candidate.failure_reason != "forge_test_failed":
                break  # gagal sungguhan, bukan salah varian
        if proof is None:
            continue
        assert proof.block == shared_block, "bukti keluar dari blok batch"
        store.add_exploit(conn, proof)
        proofs.append(proof)
        status = "PASS" if proof.passed else f"FAIL ({proof.failure_reason})"
        typer.echo(
            f"[{status}] {proof.token} block={proof.block} wbnb={proof.wbnb_received_wei}"
        )

    blocks = {p.block for p in proofs}
    if len(blocks) > 1:  # jaring bila suatu saat batch dipecah
        typer.echo(
            f"PERINGATAN: bukti lintas blok {sorted(blocks)}; laporan tidak sebanding"
        )


def _batch_targets(
    conn, chain: str, limit: int, min_reserve: float
) -> list[dict[str, str]]:
    """Pair token yang punya finding gate, satu token sekali, reserve terbesar dulu."""
    gate_tokens = {row["token"] for row in store.list_findings(conn, rule=GATE_RULE)}
    targets: list[dict[str, str]] = []
    seen: set[str] = set()
    for row in store.list_pairs(conn, chain=chain, min_reserve=min_reserve):
        if row["token"] not in gate_tokens or row["token"] in seen:
            continue
        seen.add(row["token"])
        targets.append(
            {"token": row["token"], "pair": row["address"], "wbnb": row["wbnb"]}
        )
        if len(targets) >= limit:
            break
    return targets


@app.command()
def plan(
    token: str = typer.Argument(...),
    chain: str = typer.Option("bsc", "--chain"),
    executor: str | None = typer.Option(None, "--executor"),
    burn_variant: int | None = typer.Option(None, "--burn-variant"),
    burn2: int | None = typer.Option(None, "--burn2"),
    no_simulate: bool = typer.Option(False, "--no-simulate"),
    db: Path = typer.Option(Path("reflscan.db"), "--db"),
) -> None:
    """Susun calldata + simulasi read-only (eth_call/estimateGas) pada state terkini."""
    attach_command_log("plan")
    c = _chain(chain)
    conn = _open_db(db)
    row = _pair_for_token(conn, c, token)
    if row is None:
        raise typer.BadParameter(f"pair {token} belum ada; jalankan screen dulu")
    if executor is not None and not ADDRESS_RE.match(executor):
        raise typer.BadParameter(f"executor bukan alamat 20 byte: {executor!r}")

    variant = burn_variant
    burn2_amount = burn2
    fork_passed = None
    fork_block = None
    fork_ratio = None
    for proof_row in reversed(store.list_exploits(conn)):
        if proof_row["token"] != store.normalize(token) or not proof_row["passed"]:
            continue
        fork_passed = True
        fork_block = int(proof_row["block"])
        fork_ratio = proof_row["profit_ratio_vs_reserve"]
        if variant is None and proof_row["burn_variant"] is not None:
            variant = int(proof_row["burn_variant"])
        if burn2_amount is None and proof_row["burn2_amount"] is not None:
            burn2_amount = int(proof_row["burn2_amount"])
        break

    if variant is None:
        variant = _variant_from_source(c, token)
    if burn2_amount is None:
        raise typer.BadParameter(
            "burn2 tidak diketahui: beri --burn2, atau jalankan "
            "reflscan validate --token ... yang passed dulu"
        )

    executor_addr = executor or ZERO_ADDRESS
    if executor is None:
        typer.echo(
            "CATATAN: executor kosong; 0x000…0 dipakai untuk eth_call. "
            "Beri --executor <alamat-Anda> untuk estimasi yang akurat."
        )

    w3 = liquidity_connect(_rpc_url(c), c)
    try:
        plan_model = build_plan(
            w3,
            token=token,
            pair=row["address"],
            wbnb=row["wbnb"],
            chain=c,
            executor=executor_addr,
            burn_variant=variant,
            burn2_amount=burn2_amount,
            simulate=not no_simulate,
            fork_passed=fork_passed,
            fork_block=fork_block,
            fork_profit_ratio=fork_ratio,
        )
    except PlanError as exc:
        raise typer.BadParameter(str(exc)) from None
    typer.echo(plan_model.model_dump_json(indent=2))


@app.command()
def report(
    format: str = typer.Option("json", "--format"),
    block: int | None = typer.Option(None, "--block"),
    limit: int = typer.Option(20, "--limit"),
    db: Path = typer.Option(Path("reflscan.db"), "--db"),
) -> None:
    """Ekspor hasil validate: JSON penuh, atau markdown per proof (opsional per blok)."""
    attach_command_log("report")
    conn = _open_db(db)
    rows = store.list_exploits(conn, limit=limit)
    if block is not None:
        rows = [row for row in rows if int(row["block"]) == block]
    typer.echo(f"blok: {sorted({int(row['block']) for row in rows})}")
    if format == "json":
        typer.echo(json.dumps([dict(row) for row in rows], indent=2, default=str))
    elif format == "md":
        for proof_row in rows:
            typer.echo(render_markdown(_proof_from_row(proof_row)))
            typer.echo("\n---\n")
    else:
        raise typer.BadParameter(f"format harus json atau md, bukan {format!r}")