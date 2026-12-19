# Multi-Arb Engine — Foundation v0.1

Read-only infrastructure and market-data foundation for a Binance + multi-chain DEX arbitrage platform. **No order placement, wallet signing, private keys, or fund movement are implemented.**

## Included
- FastAPI health/status endpoints
- Async PostgreSQL, Redis and NATS connection configuration
- Binance Spot, USD-M Futures and COIN-M Delivery exchange-info synchronizers
- Binance public WebSocket combined-stream market-data consumer
- EVM JSON-RPC chain registry and Solana RPC health adapter
- DEX pool registry schema/configuration foundation
- Rust calculation crate placeholder

## Quick start

```bash
cp .env.example .env
docker compose up --build -d
curl http://localhost:8000/health
curl -X POST http://localhost:8000/api/v1/market/symbols/sync
```

The API container command only starts the API; run the symbol sync endpoint explicitly. To enable background public market-data streams, set `MARKET_DATA_ENABLED=true` and restart the API. For production, replace development credentials and public RPC URLs, add TLS/network restrictions, and use managed secrets.

## Configuration
All configuration is loaded from environment variables. RPC endpoints in `.env.example` are placeholders or public shared endpoints; use dedicated providers for reliable production ingestion. The Binance public market-data endpoints do not require API keys.

## Safety boundary
This release is data-only. It does not create orders, sign transactions, deploy contracts, or hold private keys. Do not add trading permissions to API keys used by this service.

## Checks

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e '.[dev]'
ruff check .
pytest
```

## Market data worker

After the first symbol sync, set `MARKET_DATA_ENABLED=true` in `.env` and run:

```bash
docker compose exec api python -m apps.worker.market_stream
```

The worker subscribes to Binance `bookTicker` public streams for Spot, USD-M Futures and Delivery Futures, shards subscriptions into groups of 100 symbols, and publishes normalized snapshots to Redis and NATS. This is an initial book-ticker feed, not a full depth/order-book reconstruction. For depth-sensitive strategy work, implement snapshot + diff-depth sequence reconciliation before using order-book data.

## Known implementation boundaries

- DEX protocols are registered but disabled. Pool discovery requires verified factory/program addresses and protocol-specific discovery adapters; no unverified addresses are shipped.
- EVM and Solana health checks are implemented; full pool event ingestion and quote adapters are the next data-layer milestone.
- Binance symbol sync stores exchange filters and market status. Liquidity qualification is deliberately a separate policy and should be based on rolling quote volume, spread, and depth rather than listing status alone.
- Delivery Futures symbols are synchronized separately from USD-M perpetuals.


## DEX pool discovery (read-only)

The first discovery adapter indexes factory creation events for Uniswap V2/V3-compatible pools and PancakeSwap V3 on configured EVM networks. It verifies the RPC chain ID and factory bytecode before scanning. Pool records are stored disabled by default; `metadata_valid` only means basic contract metadata calls succeeded, not that a token is safe or audited. Discovery does not enable execution.

Configure EVM RPC URLs in `.env` (`EVM_ETHEREUM_RPC`, `EVM_ARBITRUM_RPC`, `EVM_BASE_RPC`, `EVM_BNB_RPC`, `EVM_OPTIMISM_RPC`). The default bootstrap starts at the current head and discovers new pools only; it does not automatically populate the full historical pool universe. For historical backfill, set a reviewed `start_block` for a protocol in `config/dex.yaml`; the worker processes up to 1,500 blocks per protocol per pass and advances a persistent cursor. Use an archive-capable RPC. If changing `start_block` after a cursor has been created, reset that protocol cursor in `dex_pool_scan_cursors` first.

API endpoints:

- `GET /api/v1/dex/protocols` — configured protocol deployments.
- `POST /api/v1/dex/pools/discover` — scan factory events (optional `?chain=base`).
- `GET /api/v1/dex/pools` — list discovered pools.
- `POST /api/v1/dex/pools/refresh?limit=100` — refresh raw V2 reserves or V3 liquidity/slot0 state.
- `GET /api/v1/dex/pools/stats` — pool counts.

Run the continuous worker with `docker compose --profile workers up -d dex-discovery`. The Solana Raydium/Orca and Aerodrome/Velodrome adapters remain disabled until their protocol-specific event decoders and verified deployments are added. Raw reserves/liquidity are not USD TVL; a pricing/oracle and token-risk layer is required before pools can be approved for arbitrage.

## DEX liquidity and price monitoring (v0.3)

The read-only monitor refreshes discovered EVM pools and stores point-in-time metrics.

- V2 pools: reserve amounts, reserve-implied spot ratio, and USD TVL estimate when a trusted token USD price is configured.
- V3 pools: `sqrtPriceX96`, tick, raw active liquidity, spot ratio, and an **active-range virtual liquidity USD estimate**. This is explicitly not total TVL; total V3 TVL requires enumerating initialized ticks/positions or an indexed liquidity dataset.
- USD prices: Chainlink feeds are opt-in in `config/price_feeds.yaml`. There is no automatic assumption that USDT/USDC equals $1. Unconfigured/stale feeds produce NULL USD valuations.
- Solana: Raydium/Orca discovery and liquidity valuation are not included in this EVM monitor yet; Solana needs its own account-layout/program adapters and price-source validation.

Configure verified Chainlink feed addresses in `config/price_feeds.yaml`, for example:

```yaml
feeds:
  - chain: ethereum
    token: '0xTOKEN_ADDRESS'
    feed: '0xCHAINLINK_AGGREGATOR_ADDRESS'
    quote: USD
    max_age_seconds: 3600
```

Run the monitor worker:

```bash
docker compose --profile workers up -d dex-liquidity
```

Or trigger one batch through the API:

```bash
curl -X POST 'http://localhost:8000/api/v1/dex/pools/monitor?limit=250'
curl 'http://localhost:8000/api/v1/dex/pools/metrics?limit=100'
```

Metrics are stored in `dex_pool_metrics`. `tvl_usd_estimate` is populated for V2 when both token prices can be established. For V3, use `active_liquidity_usd_estimate` only as an active-range estimate, not as pool TVL or executable depth. All metrics are observational and do not authorize trading.


## DEX arbitrage scanner (v0.4)

The read-only scanner evaluates same-chain 2- and 3-pool cycles using enabled pools with fresh state and trusted token USD prices. It sizes candidate trades, estimates fees and gas, ranks net-profit opportunities, and stores observations in `dex_arbitrage_opportunities`. It does not sign or submit transactions.

Before scanning:

1. Run pool discovery and liquidity monitoring.
2. Review token metadata and trusted USD prices.
3. Explicitly enable only pools that pass your token and liquidity policy.
4. Configure wrapped-native token addresses in `config/gas_tokens.yaml`.
5. Configure verified chain-specific Uniswap/PancakeSwap V3 QuoterV2 addresses in `config/dex_quoters.yaml`. V3 pools are skipped when no Quoter is configured.

Trigger one scan:

```bash
curl -X POST 'http://localhost:8000/api/v1/dex/arbitrage/scan?chain=arbitrum&min_tvl_usd=25000&min_profit_usd=0.50'
curl 'http://localhost:8000/api/v1/dex/arbitrage/opportunities?limit=100'
```

Run periodic scanning with `docker compose --profile workers up -d dex-arbitrage-scan`. Tune read-only scan defaults in `config/scanner.yaml`.

The scanner currently uses stored V2 reserve snapshots and read-only V3 Quoter calls. V3 pools are skipped unless a verified QuoterV2 address is supplied. Gas is estimated conservatively from `eth_gasPrice` and a configured wrapped-native token price; final execution costs, MEV, state changes, and atomic route simulation are not yet proven. `config/price_feeds.yaml` must contain verified, fresh USD feeds for relevant tokens, and pools remain disabled until manually reviewed/enabled. With the default empty price-feed registry and disabled pool records, a live scan will correctly return no eligible pools/opportunities. Treat results as research candidates, not executable profit. V3 active-range liquidity is a proxy, not total TVL. Automatic execution contracts are deliberately out of scope until scanner validation is complete.

## Bidirectional two-pool round-trip verification (read-only)

Run `python scripts/verify_live_round_trips.py` after installing the project dependencies. The verifier checks both `WETH -> USDC -> WETH` and `USDC -> WETH -> USDC` cycles across distinct Uniswap V2/V3 and PancakeSwap V3 pools on Ethereum, Arbitrum, and Base.

For each chain it first captures the latest block, then pins Factory lookups, V2 reserve reads, and V3 QuoterV2 `eth_call` requests to that exact block. It evaluates the first leg on one pool and the return leg on a different pool. RPC 429/5xx responses receive bounded retries.

The output ranks **gross** round-trip deltas before gas. A positive gross delta is only a quote candidate, not a confirmed net-profit opportunity: gas, MEV, execution latency, transaction simulation, state drift after the snapshot, token transfer taxes, and atomic execution are not included. The verifier never signs, submits, or broadcasts a transaction.

Offline unit tests cover both route directions, distinct-pool enforcement, chain/token-pair isolation, and quote-error handling. Run them with `python -m pytest -q`.
