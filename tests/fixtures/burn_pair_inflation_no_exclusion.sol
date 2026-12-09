// SPDX-License-Identifier: MIT
// Fixture uji, ditulis sendiri (bukan salinan token nyata).
// Sama dengan burn_pair_inflation_vulnerable.sol, TETAPI pair tidak didaftarkan ke
// exclusion di constructor. Bug inti tetap ada, jadi gate harus menolak kandidat ini
// pada kondisi #5 — bukan pada kondisi #1.
pragma solidity 0.8.19;

interface IUniswapV2FactoryMinimal {
    function getPair(address tokenA, address tokenB) external view returns (address pair);
}

contract ReflectionNoExclusion {
    string public name = "Reflection No Exclusion";
    string public symbol = "RNEX";
    uint8 public constant decimals = 18;

    address public owner;
    address public factory;
    address public wbnb;
    address public pair;

    uint256 private _tTotal;
    uint256 private _rTotal;

    mapping(address => uint256) private _rOwned;
    mapping(address => uint256) private _tOwned;
    mapping(address => bool) private _isExcludedFromReward;

    constructor(address factory_, address wbnb_) {
        owner = msg.sender;
        factory = factory_;
        wbnb = wbnb_;

        _tTotal = 1_000_000_000 * 10**18;
        _rTotal = type(uint256).max - (type(uint256).max % _tTotal);
        _rOwned[msg.sender] = _rTotal;

        // Pair disimpan, tetapi TIDAK di-exclude dari mekanisme refleksi.
        pair = IUniswapV2FactoryMinimal(factory_).getPair(address(this), wbnb_);
    }

    function totalSupply() public view returns (uint256) {
        return _tTotal;
    }

    function balanceOf(address account) public view returns (uint256) {
        if (_isExcludedFromReward[account]) {
            return _tOwned[account];
        }
        return tokenFromReflection(_rOwned[account]);
    }

    function tokenFromReflection(uint256 rAmount) public view returns (uint256) {
        return rAmount / _getRate();
    }

    function isExcludedFromReward(address account) public view returns (bool) {
        return _isExcludedFromReward[account];
    }

    function burn(address from, uint256 amount) public {
        _burn(from, amount);
    }

    /// BUG: _rTotal tidak pernah disesuaikan.
    function _burn(address account, uint256 amount) internal {
        _rOwned[account] = _rOwned[account] - amount;
        _tTotal = _tTotal - amount;
    }

    function _getRate() private view returns (uint256) {
        return _rTotal / _tTotal;
    }
}
