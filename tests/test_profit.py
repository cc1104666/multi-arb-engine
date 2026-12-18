from decimal import Decimal


def test_net_profit_arithmetic():
    gross = Decimal("12.50")
    fees = Decimal("2.00")
    gas = Decimal("1.25")
    assert gross - fees - gas == Decimal("9.25")