from decimal import Decimal, localcontext


def v2_amount_out(amount_in: int, reserve_in: int, reserve_out: int, fee_bps: Decimal) -> int:
    """Constant-product exact-input quote. Fee is expressed in basis points."""
    if amount_in <= 0 or reserve_in <= 0 or reserve_out <= 0:
        return 0
    if fee_bps < 0 or fee_bps >= Decimal(10_000):
        raise ValueError("fee_bps must be in [0, 10000)")
    with localcontext() as ctx:
        ctx.prec = 80
        fee_factor = Decimal(10_000) - fee_bps
        amount_with_fee = Decimal(amount_in) * fee_factor
        numerator = amount_with_fee * Decimal(reserve_out)
        denominator = Decimal(reserve_in) * Decimal(10_000) + amount_with_fee
        return int(numerator // denominator)


def human_to_raw(amount: Decimal, decimals: int) -> int:
    if amount < 0 or not 0 <= decimals <= 255:
        raise ValueError("invalid amount or token decimals")
    return int(amount * (Decimal(10) ** decimals))


def raw_to_human(amount: int, decimals: int) -> Decimal:
    return Decimal(amount) / (Decimal(10) ** decimals)