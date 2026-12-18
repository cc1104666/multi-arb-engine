from sqlalchemy import text
from infrastructure.db import engine

DDL = """
CREATE TABLE IF NOT EXISTS trading_symbols (
 id BIGSERIAL PRIMARY KEY,
 exchange VARCHAR(30) NOT NULL,
 symbol VARCHAR(50) NOT NULL,
 base_asset VARCHAR(30) NOT NULL,
 quote_asset VARCHAR(30) NOT NULL,
 market_type VARCHAR(20) NOT NULL,
 status VARCHAR(30),
 min_qty NUMERIC(38,18),
 step_size NUMERIC(38,18),
 tick_size NUMERIC(38,18),
 min_notional NUMERIC(38,18),
 enabled BOOLEAN DEFAULT FALSE,
 updated_at TIMESTAMPTZ DEFAULT NOW(),
 UNIQUE(exchange, symbol, market_type)
);
CREATE TABLE IF NOT EXISTS chains (
 id BIGSERIAL PRIMARY KEY,
 chain_key VARCHAR(40) UNIQUE NOT NULL,
 chain_id BIGINT,
 name VARCHAR(100) NOT NULL,
 network_type VARCHAR(20) NOT NULL,
 rpc_status VARCHAR(20) DEFAULT 'UNKNOWN',
 created_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS dex_protocols (
 id BIGSERIAL PRIMARY KEY,
 chain_key VARCHAR(40) NOT NULL,
 protocol VARCHAR(60) NOT NULL,
 family VARCHAR(60) NOT NULL,
 enabled BOOLEAN DEFAULT FALSE,
 deployment_registry_url TEXT,
 UNIQUE(chain_key, protocol)
);
CREATE TABLE IF NOT EXISTS dex_pools (
 id BIGSERIAL PRIMARY KEY,
 chain_key VARCHAR(40) NOT NULL,
 protocol VARCHAR(60) NOT NULL,
 pool_address VARCHAR(100) NOT NULL,
 token0_address VARCHAR(100) NOT NULL,
 token1_address VARCHAR(100) NOT NULL,
 fee_bps NUMERIC(12,6),
 liquidity_usd NUMERIC(38,18),
 enabled BOOLEAN DEFAULT FALSE,
 last_scanned_at TIMESTAMPTZ,
 factory_address VARCHAR(100),
 created_block BIGINT,
 creation_tx_hash VARCHAR(150),
 token0_id BIGINT,
 token1_id BIGINT,
 discovery_status VARCHAR(30) DEFAULT 'DISCOVERED',
 pool_state JSONB,
 state_updated_at TIMESTAMPTZ,
 last_state_block BIGINT,
 UNIQUE(chain_key, pool_address)
);
CREATE TABLE IF NOT EXISTS dex_tokens (
 id BIGSERIAL PRIMARY KEY,
 chain_key VARCHAR(40) NOT NULL,
 address VARCHAR(100) NOT NULL,
 symbol VARCHAR(80),
 name VARCHAR(160),
 decimals SMALLINT,
 metadata_valid BOOLEAN DEFAULT FALSE,
 created_at TIMESTAMPTZ DEFAULT NOW(),
 UNIQUE(chain_key, address)
);
CREATE TABLE IF NOT EXISTS dex_pool_scan_cursors (
 chain_key VARCHAR(40) NOT NULL,
 protocol VARCHAR(60) NOT NULL,
 last_scanned_block BIGINT NOT NULL,
 updated_at TIMESTAMPTZ DEFAULT NOW(),
 PRIMARY KEY(chain_key, protocol)
);
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS factory_address VARCHAR(100);
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS created_block BIGINT;
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS creation_tx_hash VARCHAR(150);
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS token0_id BIGINT;
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS token1_id BIGINT;
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS discovery_status VARCHAR(30) DEFAULT 'DISCOVERED';
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS pool_state JSONB;
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS state_updated_at TIMESTAMPTZ;
ALTER TABLE dex_pools ADD COLUMN IF NOT EXISTS last_state_block BIGINT;
CREATE TABLE IF NOT EXISTS dex_pool_metrics (
 id BIGSERIAL PRIMARY KEY,
 chain_key VARCHAR(40) NOT NULL,
 protocol VARCHAR(60) NOT NULL,
 pool_address VARCHAR(100) NOT NULL,
 block_number BIGINT NOT NULL,
 spot_price NUMERIC(38,18),
 token0_usd NUMERIC(38,18),
 token1_usd NUMERIC(38,18),
 tvl_usd_estimate NUMERIC(38,18),
 active_liquidity_usd_estimate NUMERIC(38,18),
 valuation_status VARCHAR(40) NOT NULL,
 metrics JSONB NOT NULL DEFAULT '{}',
 recorded_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_dex_pool_metrics_pool_time
 ON dex_pool_metrics(chain_key, pool_address, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_dex_pool_metrics_liquidity
 ON dex_pool_metrics(chain_key, tvl_usd_estimate DESC NULLS LAST);
CREATE TABLE IF NOT EXISTS dex_arbitrage_opportunities (
 id BIGSERIAL PRIMARY KEY,
 chain_key VARCHAR(40) NOT NULL,
 token_address VARCHAR(100) NOT NULL,
 amount_in_usd NUMERIC(38,18) NOT NULL,
 gross_profit_usd NUMERIC(38,18) NOT NULL,
 gas_cost_usd NUMERIC(38,18) NOT NULL,
 other_cost_usd NUMERIC(38,18) NOT NULL,
 net_profit_usd NUMERIC(38,18) NOT NULL,
 roi NUMERIC(24,14) NOT NULL,
 route JSONB NOT NULL,
 observed_at TIMESTAMPTZ NOT NULL,
 created_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_dex_arb_opportunities_time
 ON dex_arbitrage_opportunities(observed_at DESC);
CREATE INDEX IF NOT EXISTS idx_dex_arb_opportunities_chain_profit
 ON dex_arbitrage_opportunities(chain_key, net_profit_usd DESC);
"""

SEED_CHAINS = """
INSERT INTO chains (chain_key, chain_id, name, network_type) VALUES
 ('ethereum', 1, 'Ethereum', 'EVM'),
 ('arbitrum', 42161, 'Arbitrum One', 'EVM'),
 ('base', 8453, 'Base', 'EVM'),
 ('bnb', 56, 'BNB Smart Chain', 'EVM'),
 ('optimism', 10, 'Optimism', 'EVM'),
 ('solana', NULL, 'Solana', 'SOLANA')
ON CONFLICT (chain_key) DO UPDATE SET name=EXCLUDED.name, chain_id=EXCLUDED.chain_id;
"""

SEED_PROTOCOLS = """
INSERT INTO dex_protocols (chain_key, protocol, family, enabled) VALUES
 ('ethereum','uniswap_v2','constant_product_v2',TRUE),
 ('ethereum','uniswap_v3','concentrated_v3',TRUE),
 ('ethereum','uniswap_v4','hooks',FALSE),
 ('arbitrum','uniswap_v2','constant_product_v2',TRUE),
 ('arbitrum','uniswap_v3','concentrated_v3',TRUE),
 ('arbitrum','camelot','protocol_specific',FALSE),
  ('base','uniswap_v3','concentrated_v3',TRUE),
 ('base','pancakeswap_v3','concentrated_v3',TRUE),
 ('base','aerodrome','stable_and_volatile',FALSE),
  ('bnb','pancakeswap_v3','concentrated_v3',TRUE),
 ('optimism','uniswap_v2','constant_product_v2',TRUE),
 ('optimism','uniswap_v3','concentrated_v3',TRUE),
 ('optimism','velodrome','stable_and_volatile',FALSE),
 ('solana','raydium','protocol_specific',FALSE),
 ('solana','orca','whirlpool',FALSE)
ON CONFLICT (chain_key, protocol) DO UPDATE SET family=EXCLUDED.family, enabled=EXCLUDED.enabled;
"""

async def initialize_schema() -> None:
    async with engine.begin() as conn:
        for statement in DDL.split(";"):
            if statement.strip():
                await conn.execute(text(statement))
        await conn.execute(text(SEED_CHAINS))
        await conn.execute(text(SEED_PROTOCOLS))