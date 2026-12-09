from types import SimpleNamespace

from reflscan.static_analysis.detectors.burn_pair_inflation import (
    EXCLUSION_RE,
    _is_guarded,
    _public_paths,
)


def _fn(name, visibility="public", modifiers=(), body=(), writes=(), protected=False):
    nodes = [SimpleNamespace(expression=expr) for expr in body]
    return SimpleNamespace(
        name=name,
        visibility=visibility,
        modifiers=[SimpleNamespace(name=m) for m in modifiers],
        all_nodes=lambda: nodes,
        is_protected=lambda: protected,
        state_variables_written=[SimpleNamespace(name=w) for w in writes],
        solidity_signature=f"{name}()",
    )


def test_regex_exclusion_cocok_pada_nama_kanonik():
    assert EXCLUSION_RE.search("_isExcludedFromFee")
    assert EXCLUSION_RE.search("_isExcluded")
    assert EXCLUSION_RE.search("_rewardToken")
    assert not EXCLUSION_RE.search("_balances")


def test_onlyowner_literal_bukan_satu_satunya_penanda():
    assert _is_guarded(_fn("burn", modifiers=("onlyOwner",)))
    assert _is_guarded(_fn("burn", body=("require(msg.sender == owner)",)))
    assert _is_guarded(_fn("burn", protected=True))
    assert not _is_guarded(_fn("burn", body=("_burn(msg.sender, amount)",)))


def test_burn_publik_tak_terjaga_jadi_jalur():
    contract = SimpleNamespace(
        functions=[_fn("burn", writes=("_rOwned", "_tTotal"), body=("_burn(a, b)",))]
    )
    assert _public_paths(contract)


def test_transfer_ke_alamat_mati_jadi_jalur():
    contract = SimpleNamespace(
        functions=[_fn("_transfer", visibility="internal", body=("if (to == address(0))",))]
    )
    assert _public_paths(contract)


def test_burn_onlyowner_bukan_jalur():
    contract = SimpleNamespace(
        functions=[
            _fn(
                "burn",
                modifiers=("onlyOwner",),
                writes=("_rOwned", "_tTotal"),
                body=("_burn(a, b)",),
            )
        ]
    )
    assert _public_paths(contract) == []