from reflscan.fork.runner import is_passed, parse_step_logs

INDENTED = """\
Ran 1 test for test/ReflectionExploit.t.sol:ReflectionTwoBurnExploit
  STEP0_EXCLUDED_SOURCE 1
  STEP0_PAIR_EXCLUDED 1
  STEP0_RESERVE_WBNB 1000000000000000000
  STEP1_BURN1_AMOUNT 999
  STEP1_PAIR_BAL_AFTER_BURN1 1
  STEP2_BURN2_AMOUNT 3
  STEP2_INFLATION_FACTOR 2000000
  STEP3_RESERVE_WBNB_BEFORE_SWAP 1000000000000000000
  STEP3_WBNB_OUT 999999999999999999
  STEP3_WBNB_RECEIVED 999999999999999999
  STEP3_GAS_USED 300000
  STEP3_K_CHECK_PASSED 1
  STEP3_PAIR_POISONED 1
  STEP3_PAIR_BAL_WBNB_AFTER 1
  STEP3_DONE 1
[PASS] testTwoBurnDrain() (gas: 500000)
"""


def test_parse_menembus_indentasi():
    logs = parse_step_logs(INDENTED)
    assert logs["STEP0_PAIR_EXCLUDED"] == 1
    assert logs["STEP3_GAS_USED"] == 300000


def test_lolos_dengan_bukti_lengkap():
    ok, reason = is_passed(
        parse_step_logs(INDENTED), INDENTED, gas_price_wei=5_000_000_000
    )
    assert ok, reason


def test_tanpa_step3_done_gagal():
    teks = INDENTED.replace("  STEP3_DONE 1\n", "")
    ok, reason = is_passed(
        parse_step_logs(teks), INDENTED, gas_price_wei=5_000_000_000
    )
    assert not ok and reason == "step3_not_done"