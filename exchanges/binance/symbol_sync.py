from decimal import Decimal, InvalidOperation
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from exchanges.binance.client import BinancePublicClient


def _decimal_filter(filters: list[dict], filter_type: str, key: str) -> Decimal | None:
    item = next((f for f in filters if f.get("filterType") == filter_type), None)
    value = item.get(key) if item else None
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except InvalidOperation:
        return None


async def sync_market_symbols(client: BinancePublicClient, session: AsyncSession) -> dict[str, int]:
    counts: dict[str, int] = {}
    for market in ("spot", "usdm", "delivery"):
        payload = await client.exchange_info(market)
        rows = []
        for symbol in payload.get("symbols", []):
            filters = symbol.get("filters", [])
            rows.append({
                "exchange": "BINANCE", "symbol": symbol["symbol"],
                "base_asset": symbol.get("baseAsset", ""),
                "quote_asset": symbol.get("quoteAsset", ""),
                "market_type": market.upper(), "status": symbol.get("status", "UNKNOWN"),
                "min_qty": _decimal_filter(filters, "LOT_SIZE", "minQty"),
                "step_size": _decimal_filter(filters, "LOT_SIZE", "stepSize"),
                "tick_size": _decimal_filter(filters, "PRICE_FILTER", "tickSize"),
                "min_notional": _decimal_filter(filters, "MIN_NOTIONAL", "minNotional")
                    or _decimal_filter(filters, "NOTIONAL", "minNotional"),
                "enabled": symbol.get("status") == "TRADING",
            })
        stmt = text("""
            INSERT INTO trading_symbols
            (exchange, symbol, base_asset, quote_asset, market_type, status,
             min_qty, step_size, tick_size, min_notional, enabled, updated_at)
            VALUES (:exchange, :symbol, :base_asset, :quote_asset, :market_type, :status,
                    :min_qty, :step_size, :tick_size, :min_notional, :enabled, NOW())
            ON CONFLICT (exchange, symbol, market_type) DO UPDATE SET
              base_asset=EXCLUDED.base_asset, quote_asset=EXCLUDED.quote_asset,
              status=EXCLUDED.status, min_qty=EXCLUDED.min_qty,
              step_size=EXCLUDED.step_size, tick_size=EXCLUDED.tick_size,
              min_notional=EXCLUDED.min_notional, enabled=EXCLUDED.enabled,
              updated_at=NOW()
        """)
        if rows:
            await session.execute(stmt, rows)
        counts[market] = len(rows)
    await session.commit()
    return counts