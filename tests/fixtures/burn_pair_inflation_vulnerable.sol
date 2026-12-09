// SPDX-License-Identifier: MIT
// Fixture uji, ditulis sendiri (bukan salinan token nyata).
// Token refleksi bergaya SafeMoon dengan bug inti:
//   - _burn menulis _rOwned dan _tTotal, TIDAK menulis _rTotal  (Unit mismatch)
//   - burn dipanggil publik, amount mentah tanpa ikatan ke balance pemanggil
//   - pair WBNB di-exclude dari reward di constructor (lewat factory.getPair)
pragma solidity 0.8.19;

interface IUniswapV2FactoryMinimal {
    function getPair(address tokenA, address tokenB) external view returns (address pair);
}

contract ReflectionVulnerable {
    string public name = "Reflection Vulnerable";
    string public symbol = "RVUL";
    uint8 public constant decimals = 18;

    address public owner;
    address public factory;
    address public wbnb;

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

        address pair = IUniswapV2FactoryMinimal(factory_).getPair(address(this), wbnb_);
        if (pair != address(0)) {
            _isExcludedFromReward[pair] = true;
            _tOwned[pair] = 0;
        }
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

    /// Publik, tanpa access control, amount mentah tanpa syarat.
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
