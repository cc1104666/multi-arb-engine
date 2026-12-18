# Multi-Arb Engine

Private repository for a read-only, multi-chain DEX arbitrage scanner and Binance market-data foundation.

## Current release

The initial source bundle is provided in `releases/multi-arb-engine-v0.4-dex-arbitrage-scanner.zip`. Extract it to obtain the complete project tree.

## Safety

This release is scanner-only. It does not sign transactions, deploy execution contracts, place orders, or move funds. Validate RPC endpoints, pool metadata, quote freshness, gas assumptions, and slippage with paper simulations before considering execution.

## Included milestones

- v0.1: service foundation, Binance public market-data sync, database and chain configuration.
- v0.2: EVM DEX factory discovery.
- v0.3: pool liquidity and price monitoring.
- v0.4: read-only DEX arbitrage scanning, quote adapters, route search and opportunity ranking.

See the project README inside the release archive for setup, configuration, API endpoints, and known limitations.
