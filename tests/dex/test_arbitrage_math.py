from decimal import Decimal

from dex.arbitrage.math import human_to_raw, raw_to_human, v2_amount_out


def test_v2_quote_includes_fee_and_is_bounded():
    out = v2_amount_out(100_000, 1_000_000, 1_000_000, Decimal("30"))
    assert out == 90_661
    assert out < 100_000


def test_token_decimal_conversion_round_trip():
    amount = Decimal("123.456789")
    assert raw_to_human(human_to_raw(amount, 6), 6) == amount