from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator


class ProtocolDeployment(BaseModel):
    chain: str
    name: str
    family: str
    event: str | None = None
    factory: str | None = None
    start_block: int | None = None
    confirmations: int = 12
    enabled: bool = False

    @field_validator("factory")
    @classmethod
    def normalize_factory(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith("0x") or len(value) != 42:
            raise ValueError("factory must be a 20-byte EVM address")
        return value.lower()


class DEXConfig(BaseModel):
    protocols: list[ProtocolDeployment] = Field(default_factory=list)


def load_dex_config(path: str | Path = "config/dex.yaml") -> DEXConfig:
    raw: dict[str, Any] = yaml.safe_load(Path(path).read_text()) or {}
    return DEXConfig.model_validate(raw)