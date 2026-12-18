from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    database_url: str = "postgresql+asyncpg://arb:arb_dev_password@localhost:5432/arb"
    redis_url: str = "redis://localhost:6379/0"
    nats_url: str = "nats://localhost:4222"
    binance_spot_rest: str = "https://api.binance.com"
    binance_spot_ws: str = "wss://stream.binance.com:9443/stream"
    binance_futures_rest: str = "https://fapi.binance.com"
    binance_futures_ws: str = "wss://fstream.binance.com/stream"
    binance_delivery_rest: str = "https://dapi.binance.com"
    binance_delivery_ws: str = "wss://dstream.binance.com/stream"
    # Keyless public RPCs for low-volume development reads only.
    # Override these in .env with a dedicated provider for sustained indexing.
    evm_ethereum_rpc: str = "https://ethereum-rpc.publicnode.com"
    evm_arbitrum_rpc: str = "https://arb1.arbitrum.io/rpc"
    evm_base_rpc: str = "https://mainnet.base.org"
    evm_bnb_rpc: str = "https://bsc.drpc.org"
    evm_optimism_rpc: str = "https://mainnet.optimism.io"
    solana_rpc: str = "https://api.mainnet-beta.solana.com"
    market_data_enabled: bool = False
    symbol_sync_interval_seconds: int = 3600


settings = Settings()
