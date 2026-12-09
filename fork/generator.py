"""Generator test Foundry: infer varian `burn` dari ABI dan render template."""

import json
import re
from pathlib import Path
from typing import Any

from jinja2 import Environment, PackageLoader

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
TEMPLATE_NAME = "ReflectionExploit.t.sol.j2"
TEST_PATH = Path("foundry/test/ReflectionExploit.t.sol")

BURN_WITH_FROM = ("address", "uint256")
BURN_AMOUNT_ONLY = ("uint256",)

_ENV: Environment | None = None


def _env() -> Environment:
    """Environment Jinja2 dengan loader paket (template ikut di wheel)."""
    global _ENV
    if _ENV is None:
        _ENV = Environment(
            loader=PackageLoader("reflscan", "fork/templates"),
            autoescape=False,
            keep_trailing_newline=True,
        )
    return _ENV


def infer_burn_variant(abi_json: str | list[dict[str, Any]]) -> int:
    """Varian `burn` dari ABI.

    Kembalian:
    - `0` bila ada `burn(address,uint256)` (varian yang bisa membakar saldo pair),
    - `1` bila hanya ada `burn(uint256)`,
    - `ValueError` bila tidak ada `burn` sama sekali atau ABI tidak terbaca.

    Bila kedua bentuk ada, `0` yang dipakai: hanya varian itu yang bisa menargetkan
    alamat pair.
    """
    abi: Any = abi_json
    if isinstance(abi_json, str):
        try:
            abi = json.loads(abi_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"ABI bukan JSON yang sah: {exc}") from exc

    if not isinstance(abi, list):
        raise ValueError("ABI harus berupa list entri")

    signatures: set[tuple[str, ...]] = set()
    for entry in abi:
        if not isinstance(entry, dict):
            continue
        # Sebagian ABI lama tidak menulis `type` untuk fungsi.
        if entry.get("type", "function") != "function":
            continue
        if entry.get("name") != "burn":
            continue
        inputs = entry.get("inputs")
        if not isinstance(inputs, list):
            continue
        signature = tuple(
            str(item.get("type")) for item in inputs if isinstance(item, dict)
        )
        signatures.add(signature)

    if BURN_WITH_FROM in signatures:
        return 0
    if BURN_AMOUNT_ONLY in signatures:
        return 1
    raise ValueError(
        "ABI tidak memuat burn(address,uint256) maupun burn(uint256); "
        f"signature yang ditemukan: {sorted(signatures)}"
    )


def render_test(
    token: str,
    pair: str,
    wbnb: str,
    chain: str,
    block: int,
    burn_variant: int,
) -> str:
    """Render `templates/ReflectionExploit.t.sol.j2` menjadi sumber Solidity.

    `wbnb` adalah wrapped native chain ini: WBNB di BSC, WETH di ETH.
    """
    if chain not in ("bsc", "eth"):
        raise ValueError(f"chain harus 'bsc' atau 'eth', bukan {chain!r}")
    if not isinstance(block, int) or isinstance(block, bool) or block <= 0:
        raise ValueError(f"block harus bilangan bulat positif, bukan {block!r}")
    if burn_variant not in (0, 1):
        raise ValueError(f"burn_variant harus 0 atau 1, bukan {burn_variant!r}")

    token_addr = _address("token", token)
    pair_addr = _address("pair", pair)
    wbnb_addr = _address("wbnb", wbnb)
    if token_addr == pair_addr:
        raise ValueError("token dan pair tidak boleh alamat yang sama")
    if wbnb_addr in (token_addr, pair_addr):
        raise ValueError("wbnb tidak boleh sama dengan token atau pair")

    template = _env().get_template(TEMPLATE_NAME)
    return template.render(
        token=token_addr,
        pair=pair_addr,
        wbnb=wbnb_addr,
        chain=chain,
        block=int(block),
        burn_variant=int(burn_variant),
    )


def write_test(
    token: str,
    pair: str,
    wbnb: str,
    chain: str,
    block: int,
    burn_variant: int,
    path: Path = TEST_PATH,
) -> Path:
    """Render lalu timpa `foundry/test/ReflectionExploit.t.sol` (ditimpa tiap run)."""
    source = render_test(token, pair, wbnb, chain, block, burn_variant)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def _address(label: str, value: str) -> str:
    if not isinstance(value, str) or not ADDRESS_RE.match(value):
        raise ValueError(f"{label} bukan alamat 20 byte: {value!r}")
    return value.lower()